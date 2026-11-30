"""The sinus node, read from the P waves: heart rate and HRV of the atria.

With a complete (third degree) AV block the signal of the atria no longer reaches the
ventricles, and a pacemaker that paces only the ventricles (VVI) sets their rate. The sinus
node itself is untouched: it still speeds up and slows down with the nervous system, the
breath, fever and effort, and every P wave on the ECG shows when it fired. So the distance
from one P wave to the next (PP) carries what the distance between R peaks carries in a
heart without a block, and HRV, the stress score and the guided tests can be read from it.

The P waves are found by pacing.py (each beat's QRS-T taken away, what is left searched for
P-shaped bumps) every few seconds in the last 30 s; here they are collected into one series.

Less precise than from R peaks: a P wave is small and round, so its time is less certain
than an R peak's (a few ms instead of about one), which adds a little to RMSSD. A P wave
that falls on a QRS can't be seen: the PP distance around it is twice as long and is left
out. That is common: at 60 paced beats a minute about a third of the P waves fall on a QRS,
so fewer P-to-P distances count than R-to-R distances would, but those that count are exact
to about 2 ms (each P wave is lined up with the average one, pacing.refine_p).
"""

from collections import deque

import numpy as np

from ecg import state
from ecg.hrv import normal_intervals, time_domain

MERGE_S = 0.15        # two P waves closer than this are the same one, found in two looks
REMEMBER_S = 600.0
MIN_FOUND = 0.5       # at least this share of the expected P waves must be found to use them
GAP = 1.5             # a distance this many times the usual one spans a P wave that wasn't seen


class AtrialRhythm:
    """The P waves found so far, and the same readings the monitor gives for beats:
    hr, stats, rr_after, breathing and baseline_from (see protocols.py)."""

    def __init__(self, breathing=None):
        self.times: deque = deque()
        self._breathing = breathing

    def add(self, times, lo: float, hi: float):
        """P wave times (s) found in one look; only those between lo and hi are kept (near
        the ends of a look the beats are not all known yet)."""
        known = np.array(self.times) if self.times else np.empty(0)
        new = [float(t) for t in np.sort(np.asarray(times, dtype=float)) if lo <= t <= hi]
        new = [t for t in new if not len(known) or np.min(np.abs(known - t)) > MERGE_S]
        if new:
            self.times = deque(sorted([*self.times, *new]))
        while self.times and self.times[-1] - self.times[0] > REMEMBER_S:
            self.times.popleft()

    def forget(self):
        self.times.clear()

    def intervals(self):
        """end (time of the later P wave), pp (s) and which distances fit their neighbours."""
        t = np.array(self.times)
        if len(t) < 2:
            e = np.empty(0)
            return e, e, e.astype(bool)
        pp = np.diff(t)
        # the usual distance from the shorter half: many distances span a hidden P wave
        usual = float(np.median(pp[pp <= np.percentile(pp, 50)])) if len(pp) >= 4 else float(np.median(pp))
        self._seen = pp < GAP * usual      # distances that don't span a hidden P wave
        return t[1:], pp, normal_intervals(pp, self._seen)

    # ---- the readings, as Monitor gives them for beats ---------------------------

    def stats(self, t0: float, t1: float) -> dict | None:
        end, pp, normal = self.intervals()
        sel = (end > t0) & (end <= t1)
        if sel.sum() < 10:
            return None
        td = time_domain(pp[sel], normal[sel])
        if td is None:
            return None
        seen = self._seen[sel]
        # a P wave that couldn't be seen is not an irregular one: the share counts the seen distances
        return {"hr": td["mean_hr"], "rmssd_ms": td["rmssd_ms"], "sdnn_ms": td["sdnn_ms"], "n": td["n"],
                "share_normal": float(normal[sel].sum() / max(1, seen.sum())),
                "covered_s": float(end[sel][-1] - end[sel][0])}

    def hr(self, t0: float, t1: float) -> float | None:
        end, pp, normal = self.intervals()
        sel = (end > t0) & (end <= t1) & normal
        return round(60.0 / float(pp[sel].mean()), 1) if sel.sum() >= 2 else None

    def rr_after(self, t: float) -> list:
        end, pp, normal = self.intervals()
        return pp[(end > t) & normal].tolist()

    def breathing(self, t0: float, t1: float) -> float | None:
        return self._breathing(t0, t1) if self._breathing else None

    def baseline_from(self, t0: float, t1: float) -> dict | None:
        b = state.baseline_from(self, t0, t1)
        return None if b is None else {**b, "basis": "atria"}

    def found_share(self, t0: float, t1: float) -> float | None:
        """How many of the P waves the usual distance says there were have been found."""
        end, pp, normal = self.intervals()
        sel = (end > t0) & (end <= t1)
        if sel.sum() < 5 or not (normal & sel).any():
            return None
        usual = float(np.median(pp[normal & sel]))
        times = np.array(self.times)
        inside = times[(times > t0) & (times <= t1)]
        if len(inside) < 2:
            return None
        # over the stretch that holds P waves, so a look that has not reached the end yet doesn't count
        return min(1.0, len(inside) / max(1.0, (inside[-1] - inside[0]) / usual + 1))
