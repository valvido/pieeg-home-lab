"""Short guided tests, run on the live stream. Each one tells you what to do and when.

resting      3 min still (30 s to settle, 150 s measured). Lying right after waking is
             best for a day to day trend of resting heart rate and RMSSD; the result is
             also the baseline of the stress score.
orthostatic  2.5 min lying, then stand up and stand still for 3 min. The heart rate jumps
             when you stand and settles again; how far and how fast says how well the
             autonomic nervous system adapts. 30:15 ratio after Ewing et al. (1978):
             the longest beat distance around the 30th beat after standing up, divided
             by the shortest around the 15th.
recovery     start it the moment you stop exercising and stand still or walk slowly.
             The heart rate drop in the first minute (HRR) is a standard measure of
             fitness; in exercise tests a drop of 12 or less is called slow
             (Cole et al. 1999, N Engl J Med 341:1351).

A test reads the monitor's beats through a few methods of `m` (Monitor), so it can be
tested with anything that has them:
    m.stats(t0, t1)         heart rate and HRV of the beats between two times (s)
    m.hr(t0, t1)          mean heart rate in that time, from every plausible beat distance
    m.breathing(t0, t1)   median breathing rate in that time
    m.rr_after(t)         the beat distances (s) after time t, in order
    m.baseline_from(t0, t1)  heart rate, RMSSD and their spread in calm rest
    m.pacing              the pacing context (pacing.py), if the monitor has one
    m.paced_share(t0, t1) the share of paced and fusion beats in that time

With a pacemaker the tests report what still means something. The resting check gives
the heart rate and the paced share, no HRV. Standing up and the recovery after exercise
measure the device when it paces at a fixed rate ("not meaningful"); with rate response
they show the device's response; with a device that follows the atria they show the
person's own sinus node, passed on. None of them gives a "weak response" or "slow
recovery" verdict that is really the device's programming.

With a complete AV block and a ventricular pacemaker the sinus node still answers the
nervous system: when the monitor reads it from the P waves (m.atria_used, atria.py), every
test runs as without a pacemaker on the P waves instead of the beats, and says so.
"""

import numpy as np

KINDS = ("resting", "orthostatic", "recovery")


class Protocol:
    kind = ""
    total = 0.0

    def __init__(self, start: float, **options):
        self.start = start
        self.options = options

    def phase(self, elapsed: float) -> tuple[str, str]:
        raise NotImplementedError

    def state(self, now: float) -> dict:
        elapsed = now - self.start
        name, instruction = self.phase(elapsed)
        return {"kind": self.kind, "phase": name, "instruction": instruction, "options": self.options,
                "elapsed_s": round(elapsed, 1), "total_s": self.total,
                "remaining_s": round(max(0.0, self.total - elapsed), 1)}

    def finished(self, now: float) -> bool:
        return now - self.start >= self.total

    def result(self, m) -> dict:
        raise NotImplementedError


def _r(v, digits=1):
    return None if v is None else round(float(v), digits)


def _pacing(m):
    ctx = getattr(m, "pacing", None)
    return ctx if ctx and ctx.get("paced") else None


def _atria(m):
    """The P waves, when they stand in for the beats (a complete AV block, atria.py)."""
    return m.atria if getattr(m, "atria_used", False) and getattr(m, "atria", None) is not None else None


ATRIA_NOTE = ("Read from your P waves: your sinus node, which still follows your nervous system. The AV block keeps "
              "it from the ventricles, which beat at the pacemaker's rate.")


def _on_atria(test, m):
    """Run the test on the P waves, as for a heart without a pacemaker."""
    out = test.result(m.atria)
    out.update(basis="atria", paced=True)
    out["notes"].insert(0, ATRIA_NOTE)
    return out


def _device(ctx) -> str:
    """What a heart rate change means with this pacemaker: fixed, rate-response or tracking."""
    if ctx.get("kind") == "tracking":
        return "tracking"
    return "rate-response" if ctx.get("rate_response") else "fixed"


DEVICE_NOTES = {
    "fixed": "The pacemaker sets the rate, so this test measures the device, not you: not meaningful while you are paced.",
    "rate-response": "The pacemaker raises the rate with activity: the result shows the device's rate response, "
                     "not your nervous system's.",
    "tracking": "The pacemaker follows your atria, so the heart rate change is your own sinus node's, passed on by "
                "the device. The beat to beat measures are left out.",
}


class Resting(Protocol):
    kind = "resting"
    SETTLE, MEASURE = 30.0, 150.0
    total = SETTLE + MEASURE

    def phase(self, elapsed):
        posture = self.options.get("posture", "sitting")
        if elapsed < self.SETTLE:
            return "settle", f"Settle in, {posture}. Breathe normally, don't talk or move."
        return "measure", f"Measuring. Stay still, {posture}, and breathe normally."

    def result(self, m):
        if _atria(m):
            return _on_atria(self, m)
        out = {"kind": self.kind, "posture": self.options.get("posture", "sitting"), "ok": False, "notes": []}
        ctx = _pacing(m)
        if ctx:
            t0, t1 = self.start + self.SETTLE, self.start + self.total
            hr = m.hr(t0, t1)
            if hr is None:
                out["notes"].append("Too few clean beats: check the stickers, then try again.")
                return out
            out.update(ok=True, paced=True, hr=_r(hr), paced_share=_r(m.paced_share(t0, t1), 2), rmssd_ms=None)
            out["notes"].append("With a pacemaker the resting check gives the heart rate and how many beats were "
                                "paced. HRV is left out, and the result is not used as a stress baseline.")
            return out
        b = m.baseline_from(self.start + self.SETTLE, self.start + self.total)
        if b is None:
            out["notes"].append("Too few clean beats: check the stickers, then try again.")
            return out
        out.update(ok=True, **b)
        return out


class Orthostatic(Protocol):
    kind = "orthostatic"
    LIE, STAND = 150.0, 180.0
    total = LIE + STAND

    def phase(self, elapsed):
        if elapsed < 30:
            return "lie", "Lie down flat and relax. Stand up when the page tells you to."
        if elapsed < self.LIE - 10:
            return "lie", "Measuring lying down. Stay still."
        if elapsed < self.LIE:
            return "get-ready", "Get ready to stand up in a few seconds."
        if elapsed < self.LIE + 15:
            return "stand", "Stand up now, in one go, and stand still. Mind the cables."
        return "standing", "Stand still and relaxed. Sit down at once if you feel dizzy."

    def result(self, m):
        if _atria(m):
            return _on_atria(self, m)
        stand = self.start + self.LIE
        lying = m.stats(self.start + 30, stand - 10)
        out = {"kind": self.kind, "ok": False, "notes": []}
        if _pacing(m) and (lying is None or lying["share_normal"] < 0.7):   # paced beats are not NN: the rate is enough
            hr = m.hr(self.start + 30, stand - 10)
            lying = None if hr is None else {"hr": hr, "rmssd_ms": None, "share_normal": 1.0}
        if lying is None or lying["share_normal"] < 0.7:
            out["notes"].append("Too few clean beats while lying: check the stickers, then try again.")
            return out
        peak = max((v for v in (m.hr(a, a + 5) for a in np.arange(stand, stand + 40, 1.0)) if v), default=None)
        end = m.hr(stand + self.STAND - 60, stand + self.STAND)
        standing = m.stats(stand + 60, stand + self.STAND)
        rr = m.rr_after(stand)
        ratio = max(rr[19:40]) / min(rr[4:25]) if len(rr) >= 40 else None
        ctx = _pacing(m)
        if ctx:
            out["device"] = device = _device(ctx)
            out["meaningful"] = device != "fixed"
            out["notes"].append(DEVICE_NOTES[device])
            lying = {**lying, "rmssd_ms": None}
            standing = None
            ratio = None
        out.update(ok=True, lying_hr=_r(lying["hr"]), lying_rmssd_ms=_r(lying["rmssd_ms"]),
                   peak_hr=_r(peak), rise_bpm=_r(None if peak is None else peak - lying["hr"]),
                   standing_hr=_r(end), sustained_rise_bpm=_r(None if end is None else end - lying["hr"]),
                   standing_rmssd_ms=_r(standing["rmssd_ms"] if standing else None),
                   ratio_30_15=_r(ratio, 2))
        if ctx:
            return out
        if out["sustained_rise_bpm"] is not None and out["sustained_rise_bpm"] >= 30:
            out["notes"].append("The heart rate stayed 30 or more above lying. With dizziness on standing, this is "
                                "worth mentioning to a doctor (they test for 10 minutes, this is 3).")
        if ratio is not None:
            out["notes"].append("30:15 ratio of 1.04 or more is the usual response, below 1.00 a weak one."
                                if ratio >= 1.0 else "30:15 ratio below 1.00: a weak heart rate response to standing up.")
        return out


class Recovery(Protocol):
    kind = "recovery"
    total = 125.0

    def phase(self, elapsed):
        return "recover", "Stand still or walk slowly, keep the stickers still. Don't sit or lie down."

    def result(self, m):
        if _atria(m):
            return _on_atria(self, m)
        t = self.start
        out = {"kind": self.kind, "ok": False, "notes": []}
        before = [v for v in (m.hr(a, a + 5) for a in np.arange(t - 15, t, 1.0)) if v]
        at60, at120 = m.hr(t + 55, t + 65), m.hr(t + 115, t + 125)
        if not before or at60 is None:
            out["notes"].append("Too few clean beats around the end of the exercise.")
            return out
        peak = max(before)
        out.update(ok=True, peak_hr=_r(peak), hr_60s=_r(at60), hr_120s=_r(at120),
                   hrr_60_bpm=_r(peak - at60), hrr_120_bpm=_r(None if at120 is None else peak - at120))
        ctx = _pacing(m)
        if ctx:
            out["device"] = device = _device(ctx)
            out["meaningful"] = device != "fixed"
            out["notes"].append(DEVICE_NOTES[device])
            return out
        if peak < 110:
            out["notes"].append("The heart rate at the start was low: HRR means most after real effort.")
        if out["hrr_60_bpm"] <= 12:
            out["notes"].append("A drop of 12 or less in the first minute is called slow in exercise tests.")
        else:
            out["notes"].append("More than 12 in the first minute: the usual, faster recovery.")
        return out


PROTOCOLS = {"resting": Resting, "orthostatic": Orthostatic, "recovery": Recovery}
