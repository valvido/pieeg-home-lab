"""
The hub runs on the laptop between the Pi and the dashboard.

    PiEEG Server (ws://tina.local:1616)  ->  hub  ->  ws://localhost:8000/stream/ecg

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

    hub                              # Pi on tina.local
    hub --pieeg-host localhost       # together with pieeg-simulate --signal ecg

GET /status tells whether the Pi is connected and what the stream client logged.

Recordings (sessions.py): the dashboard starts a resting ECG or a Holter recording with
POST /sessions, the hub writes the raw ECG channel to recordings/ecg/ and analyses it:

    GET    /sessions                 every recording, newest first
    POST   /sessions                 {"kind": "resting" | "holter", "label": "", "seconds": 300}
    POST   /sessions/<id>/stop
    GET    /sessions/<id>            the sidecar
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
from pydantic import BaseModel

from biosignal import Chunk
from ecg import EcgConfig, EcgPipeline, LiveHeart, load_config
from hub.sessions import KINDS, Sessions
from pieeg_io.stream import DEFAULT_HOST, DEFAULT_PORT, SAMPLE_RATE, EEGStream

POLL_S = 0.04   # how often new samples are collected: 25 messages per second


class NewSession(BaseModel):
    kind: str
    label: str = ""
    seconds: float | None = None


def create_app(pieeg_host: str = DEFAULT_HOST, pieeg_port: int = DEFAULT_PORT,
               ecg_config: EcgConfig | None = None, recordings: str | Path = "recordings/ecg") -> FastAPI:
    cfg = ecg_config or EcgConfig()
    stream = EEGStream(pieeg_host, pieeg_port, raw=True)
    clients: set[WebSocket] = set()
    sessions = Sessions(Path(recordings), cfg)
    state = {"pipeline": None, "heart": None, "error": None, "stats_n": 0}

    def sample_rate() -> float:
        return float(stream.server_info.get("sample_rate") or SAMPLE_RATE)

    async def broadcast(message: str):
        for ws in list(clients):
            try:
                await ws.send_text(message)
            except Exception:   # the client went away: its handler removes it
                clients.discard(ws)

    def step() -> str | None:
        """Turn the samples that arrived since the last call into one message."""
        samples = stream.get_new()
        sessions.feed(samples)
        if not samples:
            return None
        if state["pipeline"] is None:
            state["pipeline"] = EcgPipeline(cfg, sample_rate())
            state["heart"] = LiveHeart(sample_rate())
        pipeline, heart = state["pipeline"], state["heart"]
        chunk = Chunk(data=np.array([s.uv for s in samples]), n=[s.n for s in samples], fs=pipeline.fs)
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

    async def pump():
        while True:
            try:
                message = step()
                state["error"] = None
            except Exception as e:   # shown in /status, the next batch tries again
                message, state["error"] = None, f"{type(e).__name__}: {e}"
            if message:
                await broadcast(message)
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
                "events": stream.events[-20:], "dashboards": len(clients),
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
        return sessions.start(new.kind, new.label.strip()[:60], seconds, sample_rate(), stream.url).meta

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

    @app.websocket("/stream/ecg")
    async def stream_ecg(ws: WebSocket):
        await ws.accept()
        clients.add(ws)
        try:
            while True:
                await ws.receive_text()   # nothing is expected, this waits for the disconnect
        except WebSocketDisconnect:
            pass
        finally:
            clients.discard(ws)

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
