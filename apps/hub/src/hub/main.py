"""
The hub runs on the laptop between the Pi and the dashboard.

    PiEEG Server (ws://tina.local:1616)  ->  hub  ->  ws://localhost:8000/stream/ecg
                                                   ws://localhost:8000/stream/channels

It reads the raw stream (like record.py it switches PiEEG Server's filters off, and back
on when it stops), runs the ECG pipeline on every batch of new samples and sends the
result to every connected dashboard as JSON:

    {"type": "ecg", "fs": 250, "n": [...], "raw": [...], "clean": [...], "reset": false,
     "beats": [...], "stats": {...}}

    n       sample numbers
    raw     the ECG channel as recorded, microvolts
    clean   after the bandpass and the notch
    reset   true if samples were lost before this message
    beats   sample numbers of the R peaks found since the last message (they lie up to
            half a second back)
    stats   once per second: heart rate and HRV of the last minute (ecg/live.py)

/stream/channels sends every channel of the board, for checking the stickers before a
recording (the Channels tab of the ECG dashboard), with the bandpass and notch of
configs/ecg.yaml on each of them:

    {"type": "channels", "fs": 250, "n": [...], "raw": [[...], ...], "clean": [[...], ...],
     "reset": false, "check": [...]}

    raw, clean  one list per channel, channel 1 first, microvolts
    check       once per second, one entry per channel, from the last CHECK_S seconds:
                offset (mean of the raw signal), rms (size of the clean signal) and hum
                (amplitude of the mains frequency in the raw signal), all in microvolts

    hub                              # Pi on tina.local
    hub --pieeg-host localhost       # together with pieeg-simulate --signal ecg

GET /status tells whether the Pi is connected and what the stream client logged.

Recordings (sessions.py): the dashboard starts a recording with POST /sessions, the hub
writes every channel, unfiltered, to recordings/ecg/ and analyses the ECG channel:

    GET    /sessions                 every recording, newest first
    POST   /sessions                 {"kind": "resting" | "holter" | "free", "label": "", "seconds": 300,
                                      "electrodes": {"ch1": "LA", ..., "ref": "RA", "bias": "RL"}}
                                     seconds and electrodes may be left out. "free" runs until it is
                                     stopped (at most a day unless seconds says otherwise)
    POST   /sessions/<id>/stop
    GET    /sessions/<id>            the sidecar
    GET    /sessions/<id>/csv        every sample as CSV: t, n, ch1 ... ch8, like pieeg-record
    GET    /sessions/<id>/report     the analysis (ecg/analysis.py)
    GET    /sessions/<id>/strip      ?start=<s>&seconds=10  a piece of the clean trace
    DELETE /sessions/<id>
"""

import argparse
import asyncio
import json
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from pathlib import Path

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from biosignal import Bandpass, Chain, Chunk, Notch
from ecg import EcgConfig, EcgPipeline, LiveHeart, load_config
from hub.sessions import KINDS, Sessions
from pieeg_io.stream import DEFAULT_HOST, DEFAULT_PORT, SAMPLE_RATE, EEGStream

POLL_S = 0.04   # how often new samples are collected: 25 messages per second
CHECK_S = 2.0   # s of signal behind the contact check of /stream/channels
MAINS_HZ = 50.0 # the hum the check measures when configs/ecg.yaml has no notch


class AllChannels:
    """Every channel of the board filtered like the ECG channel, and the contact check."""

    def __init__(self, cfg: EcgConfig, fs: float):
        self.fs = fs
        steps = [Bandpass(*cfg.bandpass, fs=fs, order=cfg.bandpass_order)]
        if cfg.notch:
            steps.append(Notch(cfg.notch, fs=fs, q=cfg.notch_q))
        self.clean = Chain(*steps)
        self.mains = cfg.notch or MAINS_HZ
        self.keep = int(CHECK_S * fs)
        self.raw_tail = self.clean_tail = None
        self.last_n = None

    def process(self, chunk: Chunk) -> tuple[np.ndarray, bool]:
        """The clean signal of the chunk, shape (samples, channels), and whether the
        filters started again because samples were lost."""
        gap = not chunk.follows(self.last_n)
        starts = np.flatnonzero(np.diff(chunk.n) != 1) + 1
        pieces = []
        for k, piece in enumerate(np.split(chunk.data, starts)):
            if k or gap:   # after lost samples the filter memory no longer fits
                self.clean.reset()
                self.raw_tail = self.clean_tail = None
            pieces.append(self.clean(piece))
            self._remember(piece, pieces[-1])
        self.last_n = int(chunk.n[-1])
        return np.concatenate(pieces), gap or not chunk.continuous

    def _remember(self, raw: np.ndarray, clean: np.ndarray):
        if self.raw_tail is None:
            self.raw_tail, self.clean_tail = raw, clean
        else:
            self.raw_tail = np.concatenate([self.raw_tail, raw])[-self.keep:]
            self.clean_tail = np.concatenate([self.clean_tail, clean])[-self.keep:]

    def check(self) -> list | None:
        """Offset, RMS and hum of each channel, or None before CHECK_S of signal."""
        if self.raw_tail is None or len(self.raw_tail) < self.keep:
            return None
        raw, clean = self.raw_tail, self.clean_tail
        offset = raw.mean(axis=0)
        rms = np.sqrt(np.mean((clean - clean.mean(axis=0)) ** 2, axis=0))
        wave = np.exp(-2j * np.pi * self.mains * np.arange(len(raw)) / self.fs)
        hum = 2 * np.abs(wave @ (raw - offset)) / len(raw)
        return [{"offset": round(float(o), 1), "rms": round(float(r), 2), "hum": round(float(h), 2)}
                for o, r, h in zip(offset, rms, hum)]


class NewSession(BaseModel):
    kind: str
    label: str = ""
    seconds: float | None = None
    electrodes: dict[str, str] | None = None   # which sticker on which input, kept in the sidecar


def create_app(pieeg_host: str = DEFAULT_HOST, pieeg_port: int = DEFAULT_PORT,
               ecg_config: EcgConfig | None = None, recordings: str | Path = "recordings/ecg") -> FastAPI:
    cfg = ecg_config or EcgConfig()
    stream = EEGStream(pieeg_host, pieeg_port, raw=True)
    clients: set[WebSocket] = set()            # /stream/ecg
    channel_clients: set[WebSocket] = set()    # /stream/channels
    sessions = Sessions(Path(recordings), cfg)
    state = {"pipeline": None, "heart": None, "channels": None, "error": None, "stats_n": 0, "check_n": 0}

    def sample_rate() -> float:
        return float(stream.server_info.get("sample_rate") or SAMPLE_RATE)

    async def broadcast(group: set[WebSocket], message: str):
        for ws in list(group):
            try:
                await ws.send_text(message)
            except Exception:   # the client went away: its handler removes it
                group.discard(ws)

    def step() -> tuple[str | None, str | None]:
        """Turn the samples that arrived since the last call into one message for each
        stream: (/stream/ecg, /stream/channels)."""
        samples = stream.get_new()
        sessions.feed(samples)
        if not samples:
            return None, None
        if state["pipeline"] is None:
            state["pipeline"] = EcgPipeline(cfg, sample_rate())
            state["heart"] = LiveHeart(sample_rate())
            state["channels"] = AllChannels(cfg, sample_rate())
        pipeline, heart = state["pipeline"], state["heart"]
        chunk = Chunk(data=np.array([s.uv for s in samples]), n=[s.n for s in samples], fs=pipeline.fs)
        return ecg_message(pipeline, heart, chunk), channels_message(state["channels"], chunk)

    def ecg_message(pipeline: EcgPipeline, heart: LiveHeart, chunk: Chunk) -> str:
        r = pipeline.process(chunk)
        heart.add(r.beats)   # found before the gap, if there was one
        if r.reset:
            heart.gap()
        message = {"type": "ecg", "fs": pipeline.fs, "n": r.n.tolist(),
                   "raw": np.round(r.raw, 2).tolist(),
                   "clean": np.round(r.clean, 2).tolist(), "reset": r.reset,
                   "beats": np.round(r.beats, 2).tolist()}
        now_n = int(r.n[-1])
        if not 0 <= now_n - state["stats_n"] < pipeline.fs:   # once per second
            state["stats_n"] = now_n
            message["stats"] = heart.summary(now_n)
        return json.dumps(message)

    def channels_message(channels: AllChannels, chunk: Chunk) -> str | None:
        if not channel_clients:
            return None   # nobody is looking: the filters start fresh when someone does
        clean, reset = channels.process(chunk)
        message = {"type": "channels", "fs": channels.fs, "n": chunk.n.tolist(),
                   "raw": np.round(chunk.data.T, 2).tolist(),
                   "clean": np.round(clean.T, 2).tolist(), "reset": reset}
        now_n = int(chunk.n[-1])
        if not 0 <= now_n - state["check_n"] < channels.fs:   # once per second
            state["check_n"] = now_n
            message["check"] = channels.check()
        return json.dumps(message)

    async def pump():
        while True:
            try:
                ecg, channels = step()
                state["error"] = None
            except Exception as e:   # shown in /status, the next batch tries again
                ecg = channels = None
                state["error"] = f"{type(e).__name__}: {e}"
            if ecg:
                await broadcast(clients, ecg)
            if channels:
                await broadcast(channel_clients, channels)
            await asyncio.sleep(POLL_S)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sessions.recover()
        stream.start()
        task = asyncio.create_task(pump())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            sessions.stop("the hub was closed")
            await asyncio.to_thread(stream.stop)   # switches the server filters back on

    app = FastAPI(title="PiEEG Home Lab hub", lifespan=lifespan)

    @app.get("/status")
    def status():
        error = stream.error or state["error"]
        return {"pieeg": stream.url, "connected": stream.connected,
                "samples_received": stream.samples_received,
                "server": dict(stream.server_info), "last_error": stream.last_error,
                "error": str(error) if error else None,
                "events": stream.events[-20:], "dashboards": len(clients) + len(channel_clients),
                "ecg": asdict(cfg), "recording": sessions.active.id if sessions.active else None}

    def known(session_id: str) -> dict:
        meta = sessions.meta(session_id)
        if meta is None:
            raise HTTPException(404, f"no recording {session_id}")
        return meta

    @app.get("/sessions")
    def list_sessions():
        return sessions.list()

    @app.post("/sessions")
    def start_session(new: NewSession):
        if new.kind not in KINDS:
            raise HTTPException(422, f"kind must be one of {sorted(KINDS)}")
        usual, shortest, longest = KINDS[new.kind]
        seconds = usual if new.seconds is None else new.seconds
        if not shortest <= seconds <= longest:
            raise HTTPException(422, f"a {new.kind} recording lasts {shortest:g} to {longest:g} seconds")
        if sessions.active:
            raise HTTPException(409, f"{sessions.active.id} is still recording. Stop it first.")
        if not stream.connected:
            raise HTTPException(409, f"The PiEEG is not connected ({stream.url}), there is nothing to record.")
        electrodes = {str(k)[:10]: str(v)[:60] for k, v in (new.electrodes or {}).items()} or None
        return sessions.start(new.kind, new.label.strip()[:60], seconds, sample_rate(), stream.url,
                              electrodes).meta

    @app.get("/sessions/{session_id}")
    def get_session(session_id: str):
        return known(session_id)

    @app.post("/sessions/{session_id}/stop")
    def stop_session(session_id: str):
        meta = known(session_id)
        if sessions.active and sessions.active.id == session_id:
            sessions.stop("stopped in the dashboard")
        return meta

    @app.delete("/sessions/{session_id}")
    def delete_session(session_id: str):
        known(session_id)
        if sessions.active and sessions.active.id == session_id:
            raise HTTPException(409, "This recording is still running. Stop it first.")
        sessions.delete(session_id)
        return {"deleted": session_id}

    @app.get("/sessions/{session_id}/csv")
    def download_csv(session_id: str):
        known(session_id)
        return StreamingResponse(sessions.csv(session_id), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{session_id}.csv"'})

    # Plain functions (no async): FastAPI runs them in a worker thread, so analysing a
    # whole day does not hold up the live stream.
    @app.get("/sessions/{session_id}/report")
    def report(session_id: str):
        known(session_id)
        return sessions.report(session_id)

    @app.get("/sessions/{session_id}/strip")
    def strip(session_id: str, start: float = 0.0, seconds: float = 10.0):
        known(session_id)
        return sessions.strip(session_id, max(0.0, start), min(max(seconds, 1.0), 60.0))

    async def serve(ws: WebSocket, group: set[WebSocket]):
        await ws.accept()
        group.add(ws)
        try:
            while True:
                await ws.receive_text()   # nothing is expected, this waits for the disconnect
        except WebSocketDisconnect:
            pass
        finally:
            group.discard(ws)

    @app.websocket("/stream/ecg")
    async def stream_ecg(ws: WebSocket):
        await serve(ws, clients)

    @app.websocket("/stream/channels")
    async def stream_channels(ws: WebSocket):
        await serve(ws, channel_clients)

    return app


def cli():
    p = argparse.ArgumentParser(description="Run the ECG pipeline on the live PiEEG stream "
                                            "and serve it to the dashboard.")
    p.add_argument("--pieeg-host", default=DEFAULT_HOST, help="the Pi, or localhost for pieeg-simulate")
    p.add_argument("--pieeg-port", type=int, default=DEFAULT_PORT)
    p.add_argument("--config", default="configs/ecg.yaml", help="ECG pipeline settings")
    p.add_argument("--recordings", default="recordings/ecg", help="folder for the ECG recordings")
    p.add_argument("--host", default="127.0.0.1", help="address the hub listens on")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    if not Path(a.config).exists():
        raise SystemExit(f"{a.config} not found. Run the hub from the repository root, "
                         "or name the file with --config.")
    app = create_app(a.pieeg_host, a.pieeg_port, load_config(a.config), a.recordings)
    uvicorn.run(app, host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    cli()
