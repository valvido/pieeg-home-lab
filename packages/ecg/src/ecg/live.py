"""What can be said about the heart while the stream runs: the numbers the live view shows.

Feed it the beats the pipeline finds. It remembers the last five minutes.
"""

from collections import deque

import numpy as np

from ecg.hrv import normal_intervals, time_domain

REMEMBER_S = 300.0
NOW_S = 10.0       # the heart rate "now" is the mean over this many seconds
WINDOW_S = 60.0    # HRV and the count of irregular beats look this far back
SILENT_S = 3.0     # no beat for this long: the signal counts as lost


class LiveHeart:
    def __init__(self, fs: float):
        self.fs = fs
        self.total = 0
        self._beats = deque()   # (time in s, starts_a_run): after a gap the interval before is unknown
        self._break = True

    def gap(self):
        """Samples were lost: the next beat does not follow the previous one."""
        self._break = True

    def add(self, beats):
        """Sample numbers of new R peaks, in order."""
        for n in beats:
            self._beats.append((float(n) / self.fs, self._break))
            self._break = False
            self.total += 1
        while self._beats and self._beats[-1][0] - self._beats[0][0] > REMEMBER_S:
            self._beats.popleft()

    def summary(self, now_n: int) -> dict:
        """The state at sample number now_n, ready to be sent as JSON."""
        now = now_n / self.fs
        out = {"beats": self.total, "signal": "waiting", "hr": None, "hr_minute": None,
               "rmssd_ms": None, "sdnn_ms": None, "irregular": None, "window_s": 0.0}
        if not self._beats:
            return out
        t = np.array([b[0] for b in self._beats])
        starts = np.array([b[1] for b in self._beats])
        out["signal"] = "ok" if now - t[-1] <= SILENT_S else "lost"
        if out["signal"] == "lost" or len(t) < 2:
            return out
        rr, end, usable = np.diff(t), t[1:], ~starts[1:]
        normal = normal_intervals(rr, usable)

        recent = usable & (end > now - NOW_S) & (rr >= 0.25) & (rr <= 3.0)
        if recent.sum() >= 2:
            out["hr"] = round(60.0 / float(rr[recent].mean()), 1)
        minute = end > now - WINDOW_S
        if (minute & usable).sum() >= 2:
            out["window_s"] = round(float(min(WINDOW_S, now - end[minute & usable][0])), 1)
        if (minute & normal).sum() >= 20:
            stats = time_domain(rr[minute], normal[minute])
            if stats:
                out["hr_minute"] = round(stats["mean_hr"], 1)
                out["sdnn_ms"] = round(stats["sdnn_ms"], 1)
                out["rmssd_ms"] = None if stats["rmssd_ms"] is None else round(stats["rmssd_ms"], 1)
            out["irregular"] = int((minute & usable & ~normal).sum())
        return out


def with_pacing(stats: dict, pacing: dict | None, hrv: dict | None) -> dict:
    """The live numbers read for a paced heart. LiveHeart sees one lead and no beat shapes, so
    with a pacemaker its HRV would mix paced and own beats: it is replaced by the monitor's,
    which uses the person's own beats only (monitor.py), and the paced share is added.

    pacing: Monitor.pacing_summary(). hrv: the "hrv" part of the monitor's last summary."""
    if not pacing or not pacing.get("paced"):
        return stats
    hrv = hrv or {}
    return {**stats, "paced": True, "paced_share": pacing.get("paced_share"),
            "lower_rate": pacing.get("lower_rate"),
            "rmssd_ms": hrv.get("rmssd_ms"), "sdnn_ms": hrv.get("sdnn_ms"),
            "hrv_note": hrv.get("note") or "Not meaningful while the pacemaker sets the rhythm."}
