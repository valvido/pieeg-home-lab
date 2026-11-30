"""Recordings made from the dashboard: a resting ECG of a few minutes, a Holter recording
that runs for up to a day, or a free recording that runs until it is stopped (the Record
button of the Channels tab).

Each recording is two files in recordings/ecg/, plus a third once it was analysed:

    <id>.f32          every channel of the board as recorded (raw, microvolts): 32 bit
                      floats, little endian, one row of n_channels values per sample,
                      nothing else. numpy.fromfile(path, "<f4").reshape(-1, n_channels)
    <id>.json         the sidecar: what, when, how long, which sticker on which input,
                      where samples are missing, and the pacemaker profile at the time
    <id>.report.json  the analysis of the ECG channel (ecg.analyze), computed when the
                      report is first opened

GET /sessions/<id>/csv gives the same samples as a CSV with the columns of pieeg-record
(t, n, ch1 ... ch8). Eight channels at 250 samples per second are 8 kB/s on disk, about
700 MB for a day (a CSV of the same day would be about 2 GB).

Recordings made before all channels were kept hold the ECG channel only: their sidecar
has no n_channels, and they are read as one channel.

Samples are written as they arrive. If the hub is closed or the laptop sleeps, the file
ends there and stays readable; the next start of the hub marks it "interrupted".
"""

import json
import re
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

from biosignal import Chunk
from ecg import EcgConfig, EcgPipeline, analyze
from ecg.analysis import VERSION, segment_times

KINDS = {
    # kind: (default length, shortest, longest) in seconds
    "resting": (300.0, 5.0, 3600.0),
    "holter": (24 * 3600.0, 60.0, 48 * 3600.0),
    "free": (24 * 3600.0, 1.0, 48 * 3600.0),   # runs until it is stopped, at most a day by default
}
CSV_ROWS = 25_000      # samples per piece of a CSV download
SAVE_EVERY_S = 5.0     # how often the sidecar of a running recording is written
LATE_S = 5.0           # a recording ends this long after its planned end, samples or not
STRIP_LEAD_IN_S = 20   # s of signal before a strip, so the filters and the detector have settled
ID = re.compile(r"^[A-Za-z0-9_-]+$")


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")


def write_json(path: Path, data: dict):
    """Write through a temporary file: a crash never leaves half a sidecar."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class Recorder:
    """The one recording that is running. The hub hands it every new sample."""

    def __init__(self, folder: Path, kind: str, label: str, seconds: float, fs: float,
                 channel: int, source: str, electrodes: dict | None = None, pacemaker: dict | None = None):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = "_".join(filter(None, [stamp, kind, safe_name(label)]))
        self.id, k = stem, 2
        while (folder / f"{self.id}.json").exists():
            self.id, k = f"{stem}_{k}", k + 1
        self.path = folder / f"{self.id}.f32"
        self.sidecar = folder / f"{self.id}.json"
        self.fs, self.channel = fs, channel
        self.meta = {
            "id": self.id, "kind": kind, "label": label, "status": "recording",
            "start_time": None, "end_time": None,
            "time_note": "Pi's clock, written in the laptop's time zone with its UTC offset",
            "planned_duration_s": seconds, "duration_s": 0.0, "sample_rate_hz": fs, "n_samples": 0,
            "channel": channel, "channel_note": "the input the ECG analysis reads, counted from 1",
            "n_channels": None, "electrodes": electrodes or None, "units": "microvolts",
            "units_note": "As converted by PiEEG Server. Read against the ADS1299 datasheet that is half "
                          "the true value at gain 1; see the README note and Mission 5.",
            "data_filtering": "none: the hub keeps PiEEG Server's filters off, the file holds the unfiltered signal",
            "file_format": "32 bit float, little endian, one row of n_channels values per sample, "
                           "channel 1 first",
            "segments": [], "segments_note": "Each entry starts a run of consecutive samples: index is the "
                                             "position in the file, n the server's sample number, t its clock "
                                             "time. Between two entries samples are missing.",
            "missing_samples": 0, "end_reason": None, "source": source,
            "pacemaker": pacemaker, "pacemaker_note": "the pacemaker profile when the recording started; "
                                                       "the report reads the recording with it",
            "recorded_with": "pieeg-home-lab hub",
        }
        self._file = self.path.open("wb")
        self._last_n = self._first_t = self._last_t = None
        self._started = self._saved = time.monotonic()
        self.done = False
        write_json(self.sidecar, self.meta)

    def add(self, samples) -> bool:
        """Write new samples. Returns True when the planned length is reached."""
        if self.done or not samples:
            return self.done
        if self.meta["n_channels"] is None:
            self.meta["n_channels"] = len(samples[0].uv)
        width = self.meta["n_channels"]
        values = []
        for s in samples:
            if self._first_t is not None and s.t - self._first_t >= self.meta["planned_duration_s"]:
                self.done = True   # by the Pi's clock, so a gap does not make the recording longer
                break
            if self._last_n is None or s.n != self._last_n + 1:
                if self._last_n is not None and s.n > self._last_n:
                    self.meta["missing_samples"] += s.n - self._last_n - 1
                self.meta["segments"].append({"index": self.meta["n_samples"] + len(values), "n": s.n, "t": s.t})
            if self._first_t is None:
                self._first_t = s.t
                self.meta["start_time"] = datetime.fromtimestamp(s.t).astimezone().isoformat(timespec="milliseconds")
            row = list(s.uv[:width])
            values.append(row + [float("nan")] * (width - len(row)))   # never a shifted column
            self._last_n, self._last_t = s.n, s.t
        if values:
            self._file.write(np.asarray(values, dtype="<f4").tobytes())
            self._file.flush()
            self.meta["n_samples"] += len(values)
            self.meta["duration_s"] = round(self.meta["n_samples"] / self.fs, 3)
        if self.done:
            self.close("planned length reached")
        elif time.monotonic() - self._saved > SAVE_EVERY_S:
            self._saved = time.monotonic()
            write_json(self.sidecar, self.meta)
        return self.done

    def overdue(self) -> bool:
        """True if the planned end has passed without the samples to reach it."""
        return time.monotonic() - self._started > self.meta["planned_duration_s"] + LATE_S

    def close(self, reason: str):
        if self._file.closed:
            return
        self._file.close()
        self.done = True
        complete = reason == "planned length reached" and not self.meta["missing_samples"]
        self.meta.update(
            status="complete" if complete or reason == "stopped in the dashboard" else "incomplete",
            end_reason=reason,
            end_time=None if self._last_t is None else
            datetime.fromtimestamp(self._last_t).astimezone().isoformat(timespec="milliseconds"))
        write_json(self.sidecar, self.meta)


class Sessions:
    """The recordings in one folder."""

    def __init__(self, folder: Path, cfg: EcgConfig):
        self.folder, self.cfg = Path(folder), cfg
        self.active: Recorder | None = None

    def recover(self):
        """Recordings a previous hub was still writing when it ended."""
        for side in self.folder.glob("*.json"):
            if side.name.endswith(".report.json"):
                continue
            meta = self._read(side)
            if meta and meta.get("status") == "recording":
                data = side.with_suffix(".f32")
                n = data.stat().st_size // (4 * (meta.get("n_channels") or 1)) if data.exists() else 0
                meta.update(status="interrupted", n_samples=n, end_reason="the hub ended during the recording",
                            duration_s=round(n / meta.get("sample_rate_hz", 250), 3))
                write_json(side, meta)

    def start(self, kind: str, label: str, seconds: float, fs: float, source: str,
              electrodes: dict | None = None, pacemaker: dict | None = None) -> Recorder:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.active = Recorder(self.folder, kind, label, seconds, fs, self.cfg.channel, source, electrodes, pacemaker)
        return self.active

    def stop(self, reason: str):
        if self.active:
            self.active.close(reason)
            self.active = None

    def feed(self, samples):
        """Called by the hub with every batch of new samples (also an empty one)."""
        rec = self.active
        if rec is None:
            return
        if rec.add(samples):
            self.active = None
        elif rec.overdue():
            self.stop("connection lost before the planned end")

    # ---- reading ---------------------------------------------------------

    def meta(self, session_id: str) -> dict | None:
        if not ID.match(session_id):
            return None
        if self.active and self.active.id == session_id:
            return self.active.meta
        return self._read(self.folder / f"{session_id}.json")

    def list(self) -> list:
        """Every recording, newest first, without the long lists."""
        out = []
        for side in sorted(self.folder.glob("*.json"), reverse=True):
            if side.name.endswith(".report.json"):
                continue
            meta = self.meta(side.stem)
            if meta and "kind" in meta:
                out.append({k: meta.get(k) for k in (
                    "id", "kind", "label", "status", "start_time", "planned_duration_s", "duration_s",
                    "missing_samples", "end_reason", "n_channels", "summary")})
        return out

    def delete(self, session_id: str):
        for suffix in (".f32", ".json", ".report.json"):
            (self.folder / f"{session_id}{suffix}").unlink(missing_ok=True)

    def samples(self, meta: dict) -> np.ndarray:
        """Every channel, shape (samples, channels), read from disk as needed."""
        path = self.folder / f"{meta['id']}.f32"
        width = meta.get("n_channels") or 1
        n = min(meta["n_samples"], path.stat().st_size // (4 * width)) if path.exists() else 0
        if not n:
            return np.empty((0, width), dtype="<f4")
        return np.memmap(path, dtype="<f4", mode="r", shape=(n, width))

    def raw(self, meta: dict) -> np.ndarray:
        """The ECG channel."""
        data = self.samples(meta)
        return data[:, meta["channel"] - 1] if meta.get("n_channels") else data[:, 0]

    def csv(self, session_id: str):
        """The recording as CSV text, piece by piece: t, n, ch1 ... like pieeg-record.
        t is the Pi's clock and n its sample number, both counted on from the start of
        each run of consecutive samples."""
        meta = self.meta(session_id)
        data, fs = self.samples(meta), meta["sample_rate_hz"]
        names = [f"ch{k + 1}" for k in range(data.shape[1])] if meta.get("n_channels") else [f"ch{meta['channel']}"]
        yield ",".join(["t", "n"] + names) + "\n"
        segments = meta["segments"] or [{"index": 0, "n": 0, "t": 0.0}]
        bounds = [s["index"] for s in segments] + [len(data)]
        for seg, a, b in zip(segments, bounds[:-1], bounds[1:]):
            for start in range(a, b, CSV_ROWS):
                stop = min(b, start + CSV_ROWS)
                k = np.arange(start - a, stop - a)
                lines = []
                for t, n, row in zip(seg["t"] + k / fs, seg["n"] + k, data[start:stop]):
                    lines.append(f"{t:.3f},{n}," + ",".join(f"{v:.2f}" for v in row) + "\n")
                yield "".join(lines)

    def report(self, session_id: str) -> dict:
        """The analysis of a recording. A finished recording is analysed once and the
        result is stored; a running one is analysed as far as it got."""
        meta = dict(self.meta(session_id))
        cache = self.folder / f"{session_id}.report.json"
        running = meta["status"] == "recording"
        if not running and cache.exists():
            stored = self._read(cache)
            if stored and stored.get("version") == VERSION and stored.get("n_samples") == meta["n_samples"]:
                return stored
        segments = [dict(s) for s in meta["segments"]]
        report = analyze(self.raw(meta), meta["sample_rate_hz"], self.cfg, segments, meta["start_time"],
                         pacemaker=meta.get("pacemaker"))
        report["n_samples"] = meta["n_samples"]
        if not running:
            write_json(cache, report)
            rate = report["heart_rate"] or {}
            meta["summary"] = {"beats": report["beats"], "hr_mean": rate.get("mean"),
                               "hr_min": rate.get("min"), "hr_max": rate.get("max")}
            write_json(self.folder / f"{session_id}.json", meta)
        return report

    def strip(self, session_id: str, start_s: float, seconds: float) -> dict:
        """A piece of the clean trace with its beats, to look at an event. start_s is
        counted like in the report: seconds since the start, gaps included."""
        meta = self.meta(session_id)
        fs, raw = meta["sample_rate_hz"], self.raw(meta)
        segments = meta["segments"] or [{"index": 0}]
        index = np.array([s["index"] for s in segments] + [len(raw)])
        began = segment_times(segments, fs)
        k = int(np.clip(np.searchsorted(began, start_s, side="right") - 1, 0, len(segments) - 1))
        a = int(np.clip(index[k] + round((start_s - began[k]) * fs), index[k], max(index[k], index[k + 1] - 1)))
        b = int(min(index[k + 1], a + round(seconds * fs)))
        lead = int(max(index[k], a - STRIP_LEAD_IN_S * fs))
        pipeline = EcgPipeline(replace(self.cfg, channel=1), fs)   # the file holds the ECG channel only
        r = pipeline.process(Chunk(np.asarray(raw[lead:b], dtype=float), np.arange(lead, b), fs))
        beats = np.r_[r.beats, pipeline.finish()[0]]
        beats = beats[(beats >= a) & (beats < b)]
        to_time = lambda i: began[k] + (np.asarray(i) - index[k]) / fs
        return {"fs": fs, "t": np.round(to_time(np.arange(a, b)), 3).tolist(),
                "clean": np.round(r.clean[a - lead:], 1).tolist(),
                "beats": np.round(to_time(beats), 3).tolist()}

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
