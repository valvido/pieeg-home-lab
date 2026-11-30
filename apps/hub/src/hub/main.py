"""
The hub runs on the laptop between the Pi and the dashboard.

    PiEEG Server (ws://tina.local:1616)  ->  hub  ->  ws://localhost:8000/stream/ecg
                                                   ws://localhost:8000/stream/channels
                                                   ws://localhost:8000/stream/monitor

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

/stream/monitor is the 12 lead monitor (ecg/monitor.py, the Monitor tab): all eight
channels as the twelve standard leads, and what is read from them:

    {"type": "monitor", "fs": 250, "n": [...], "leads": {"I": [...], ..., "V6": [...]},
     "reset": false, "beats": [...], "summary": {...}, "report": {...}}

    leads    the live filtered leads, µV
    summary  once per second: heart rate, rhythm and beat labels, HRV, breathing, the
             stress score against the baseline, the trend and the running test
    report   every REPORT_S seconds: the average beat in 12 leads, its intervals, axis
             and amplitudes, and the findings in plain words

The guided tests of the monitor (ecg/protocols.py) run in the hub, so they go on when
the page is closed. Their results are kept in recordings/ecg/checks/history.jsonl:

    POST   /monitor/tests            {"kind": "resting" | "orthostatic" | "recovery",
                                      "posture": "lying" | "sitting"}
    DELETE /monitor/tests            cancel the running test
    GET    /monitor/history          every result so far, oldest first

    hub                              # Pi on tina.local
    hub --pieeg-host localhost       # together with pieeg-simulate --signal ecg

GET /status tells whether the Pi is connected and what the stream client logged, the
pacing context of the monitor (pacing: is the rhythm paced, what kind, lower rate, ...) and
the lead off check (lead_off: whether the ADS1299's lead off detection is on, if the server
reports its registers; with a pacemaker it must be off).

The pacemaker profile, what the person said about their device, is kept in
recordings/ecg/pacemaker.json, next to the guided test history. One profile, as there is one
baseline. What the person enters wins over what the ECG suggests (ecg/pacing.py):

    GET    /pacemaker                {"profile": {...} | null, "pacing": {...}}
    PUT    /pacemaker                {"has_pacemaker": true, "lower_rate": 60, "mode": "VVI", ...}
    DELETE /pacemaker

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
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import uvicorn
from fastapi import Body, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from biosignal import Bandpass, Chain, Chunk, Notch
from ecg import EcgConfig, EcgPipeline, LiveHeart, load_config, pacing
from ecg.leads import LEADS, twelve_leads
from ecg.live import with_pacing
from ecg.monitor import Monitor
from ecg.protocols import KINDS as TEST_KINDS
from hub.sessions import KINDS, Sessions
from pieeg_io.stream import DEFAULT_HOST, DEFAULT_PORT, SAMPLE_RATE, EEGStream

POLL_S = 0.04   # how often new samples are collected: 25 messages per second
CHECK_S = 2.0   # s of signal behind the contact check of /stream/channels
MAINS_HZ = 50.0 # the hum the check measures when configs/ecg.yaml has no notch
REPORT_S = 5.0  # s between two 12 lead reports of /stream/monitor
BASELINE_H = 16 # a resting check younger than this is the stress baseline when the hub starts


class History:
    """The results of the monitor's tests, one JSON line each."""

    def __init__(self, path: Path):
        self.path = path

    def all(self) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue   # a line cut short by a crash
        return out

    def add(self, result: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(result) + "\n")

    def baseline(self, now: datetime, profile: dict | None = None) -> dict | None:
        """The last good resting check, if it is recent enough to stand for today. With a
        pacemaker profile that is newer than the check, it is marked before_profile."""
        for r in reversed(self.all()):
            if r.get("kind") != "resting" or not r.get("ok") or r.get("rmssd_ms") is None:
                continue
            try:
                at = datetime.fromisoformat(r["at"])
            except (KeyError, ValueError):
                continue
            if now - at > timedelta(hours=BASELINE_H):
                return None
            keys = ("hr", "rmssd_ms", "sdnn_ms", "ln_rmssd", "ln_rmssd_sd", "hr_sd", "breathing", "beats",
                    "share_normal", "posture", "at", "basis")
            out = {**{k: r.get(k) for k in keys}, "source": "resting check"}
            if profile and profile.get("has_pacemaker") and str(profile.get("updated_at", "")) > str(r["at"]):
                out["before_profile"] = True
            return out
        return None


class PacemakerStore:
    """The one pacemaker profile, as a small JSON file."""

    def __init__(self, path: Path):
        self.path = path

    def get(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) and "has_pacemaker" in data else None

    def put(self, profile: dict) -> dict:
        profile = {**profile, "updated_at": datetime.now().isoformat(timespec="seconds")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return profile

    def delete(self):
        self.path.unlink(missing_ok=True)


# The ADS1299 registers of lead off detection: any of these set sends a test current
LEAD_OFF = ("LOFF_SENSP", "LOFF_SENSN")
CONFIG4_LOFF = 0x02   # PD_LOFF_COMP: the lead off comparators are on


def lead_off_state(registers: dict | None, profile: dict | None) -> dict:
    """Whether lead off detection is on, from the registers the server reported."""
    paced = bool(profile and profile.get("has_pacemaker"))
    if not registers:
        return {"known": False, "on": None, "warning": None, "registers": None}

    def value(key):
        v = registers.get(key, 0)
        try:
            return int(v, 0) if isinstance(v, str) else int(v)
        except (TypeError, ValueError):
            return 0
    on = any(value(k) for k in LEAD_OFF) or bool(value("CONFIG4") & CONFIG4_LOFF)
    warning = None
    if on and paced:
        warning = ("Lead off detection is ON in the ADS1299. It sends a test current through the electrodes, in the "
                   "band a pacemaker listens to. Take the stickers off and switch it off (LOFF_SENSP, LOFF_SENSN and "
                   "CONFIG4 to 0x00) before recording. See docs/safety.md, Pacemakers and ICDs.")
    return {"known": True, "on": on, "warning": warning, "registers": registers}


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


class NewTest(BaseModel):
    kind: str
    posture: str | None = None


class NewSession(BaseModel):
    kind: str
    label: str = ""
    seconds: float | None = None
    electrodes: dict[str, str] | None = None   # which sticker on which input, kept in the sidecar


def create_app(pieeg_host: str = DEFAULT_HOST, pieeg_port: int = DEFAULT_PORT,
               ecg_config: EcgConfig | None = None, recordings: str | Path = "recordings/ecg") -> FastAPI:
    cfg = ecg_config or EcgConfig()
    stream = EEGStream(pieeg_host, pieeg_port, raw=True, ask_registers=True)
    clients: set[WebSocket] = set()            # /stream/ecg
    channel_clients: set[WebSocket] = set()    # /stream/channels
    monitor_clients: set[WebSocket] = set()    # /stream/monitor
    sessions = Sessions(Path(recordings), cfg)
    history = History(Path(recordings) / "checks" / "history.jsonl")
    pacemaker = PacemakerStore(Path(recordings) / "pacemaker.json")
    state = {"pipeline": None, "heart": None, "channels": None, "monitor": None, "error": None,
             "stats_n": 0, "check_n": 0, "summary_n": 0, "report_n": None}

    def sample_rate() -> float:
        return float(stream.server_info.get("sample_rate") or SAMPLE_RATE)

    async def broadcast(group: set[WebSocket], message: str):
        for ws in list(group):
            try:
                await ws.send_text(message)
            except Exception:   # the client went away: its handler removes it
                group.discard(ws)

    def step() -> tuple[str | None, str | None, str | None]:
        """Turn the samples that arrived since the last call into one message for each
        stream: (/stream/ecg, /stream/channels, /stream/monitor)."""
        samples = stream.get_new()
        sessions.feed(samples)
        if not samples:
            return None, None, None
        if state["pipeline"] is None:
            state["pipeline"] = EcgPipeline(cfg, sample_rate())
            state["heart"] = LiveHeart(sample_rate())
            state["channels"] = AllChannels(cfg, sample_rate())
        pipeline, heart = state["pipeline"], state["heart"]
        chunk = Chunk(data=np.array([s.uv for s in samples]), n=[s.n for s in samples], fs=pipeline.fs)
        return (ecg_message(pipeline, heart, chunk), channels_message(state["channels"], chunk),
                monitor_message(chunk))

    def get_monitor() -> Monitor:
        if state["monitor"] is None:
            profile = pacemaker.get()
            state["monitor"] = Monitor(cfg, sample_rate(), baseline=history.baseline(datetime.now(), profile),
                                       profile=profile)
        return state["monitor"]

    def monitor_message(chunk: Chunk) -> str | None:
        """The monitor runs all the time, so a test goes on with the page closed."""
        if chunk.data.shape[1] < 8:
            return None
        monitor = get_monitor()
        fed = monitor.feed(chunk)
        now_n = int(chunk.n[-1])
        message = {"type": "monitor", "fs": monitor.fs, "n": chunk.n.tolist(), "reset": fed["reset"],
                   "beats": np.round(fed["beats"], 2).tolist()}
        if not 0 <= now_n - state["summary_n"] < monitor.fs:   # once per second
            state["summary_n"] = now_n
            message["summary"] = monitor.tick(now_n)
            state["hrv"] = message["summary"]["hrv"]
            for result in monitor.finished:
                result["at"] = datetime.now().isoformat(timespec="seconds")
                history.add(result)
                if monitor.baseline and result.get("kind") == "resting" and result.get("ok"):
                    monitor.baseline["at"] = result["at"]
            monitor.finished.clear()
        if not monitor_clients:
            return None
        leads = twelve_leads(fed["clean"])
        message["leads"] = {name: np.round(leads[:, k], 1).tolist() for k, name in enumerate(LEADS)}
        last = state["report_n"]
        if last is None or not 0 <= now_n - last < REPORT_S * monitor.fs:
            state["report_n"] = now_n
            message["report"] = monitor.report()
        return json.dumps(message)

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
            monitor = state["monitor"]
            message["stats"] = with_pacing(heart.summary(now_n), monitor.pacing_summary() if monitor else None,
                                           state.get("hrv"))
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
                ecg, channels, monitor = step()
                state["error"] = None
            except Exception as e:   # shown in /status, the next batch tries again
                ecg = channels = monitor = None
                state["error"] = f"{type(e).__name__}: {e}"
            if ecg:
                await broadcast(clients, ecg)
            if channels:
                await broadcast(channel_clients, channels)
            if monitor:
                await broadcast(monitor_clients, monitor)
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
                "events": stream.events[-20:], "dashboards": len(clients) + len(channel_clients) + len(monitor_clients),
                "ecg": asdict(cfg), "recording": sessions.active.id if sessions.active else None,
                "pacing": pacing_now(), "lead_off": lead_off_state(stream.registers, pacemaker.get())}

    def pacing_now() -> dict:
        if state["monitor"] is not None:
            return state["monitor"].pacing_summary()
        return pacing.context(None, pacemaker.get())

    @app.get("/pacemaker")
    def get_pacemaker():
        return {"profile": pacemaker.get(), "pacing": pacing_now()}

    # async: the monitor is changed between two batches of the pump, never during one
    @app.put("/pacemaker")
    async def put_pacemaker(body: dict = Body(...)):
        try:
            profile = pacemaker.put(pacing.clean_profile(body))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        monitor = state["monitor"]
        if monitor is not None:
            monitor.set_profile(profile)
            if profile["has_pacemaker"] and monitor.baseline:
                monitor.baseline["before_profile"] = True
        return {"profile": profile, "pacing": pacing_now()}

    @app.delete("/pacemaker")
    async def delete_pacemaker():
        pacemaker.delete()
        if state["monitor"] is not None:
            state["monitor"].set_profile(None)
        return {"profile": None, "pacing": pacing_now()}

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
                              electrodes, pacemaker.get()).meta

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

    @app.websocket("/stream/monitor")
    async def stream_monitor(ws: WebSocket):
        state["report_n"] = None   # the newcomer gets the 12 lead report with the next batch
        await serve(ws, monitor_clients)

    # async: these run on the event loop, between two batches of the pump, never during one
    @app.post("/monitor/tests")
    async def start_test(new: NewTest):
        if new.kind not in TEST_KINDS:
            raise HTTPException(422, f"kind must be one of {list(TEST_KINDS)}")
        if new.posture not in (None, "lying", "sitting"):
            raise HTTPException(422, "posture must be lying or sitting")
        if not stream.connected or state["monitor"] is None:
            raise HTTPException(409, f"The PiEEG is not connected ({stream.url}), there is nothing to measure.")
        monitor = state["monitor"]
        if monitor.protocol is not None:
            raise HTTPException(409, f"The {monitor.protocol.kind} test is still running. Cancel it first.")
        options = {"posture": new.posture} if new.posture else {}
        return monitor.start(new.kind, **options)

    @app.delete("/monitor/tests")
    async def cancel_test():
        if state["monitor"] is not None:
            state["monitor"].cancel()
        return {"cancelled": True}

    @app.get("/monitor/history")
    def monitor_history():
        return history.all()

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
