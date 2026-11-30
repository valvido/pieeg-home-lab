"""How activated you are right now, compared with your own resting baseline.

The heart does not measure stress. What it shows is the balance of the two branches of
the autonomic nervous system: the calming (parasympathetic, vagal) branch slows the
heart and makes the time between beats vary from beat to beat; stress, effort and
alertness take that branch back, so the heart speeds up and the beat to beat changes
shrink. RMSSD measures those changes; it is the most robust short term measure of
vagal activity (Shaffer and Ginsberg 2017, Front. Public Health 5:258).

RMSSD differs several fold between healthy people, so a number alone says little. The
score compares the last minute with a baseline of your own (a resting check, or the
first calm minutes of the session):

    calm part     how far ln(RMSSD) is below the baseline, in units of how much it
                  varied during the baseline itself
    rate part     how far the heart rate is above the baseline, in the same way
    score         0.6 * calm part + 0.4 * rate part, from -3 (much calmer) to +3

LF/HF is left out on purpose: it does not measure the sympathetic "stress" branch,
as was long believed (Billman 2013, Front. Physiol. 4:26).

What moves the score besides stress: moving, talking, standing up, coffee, a recent
workout, and breathing (slow deep breaths raise RMSSD by themselves). The notes say
when one of those is likely.
"""

import numpy as np

CALM_WEIGHT, RATE_WEIGHT = 0.6, 0.4
MIN_LN_SD = 0.12      # the baseline's own spread of ln(RMSSD) is at least this
MIN_HR_SD = 2.5       # bpm
MIN_NORMAL = 40       # normal beat distances needed in the minute


def baseline_from(source, t0: float, t1: float) -> dict | None:
    """Heart rate, RMSSD and their spread in calm rest between t0 and t1. source has
    stats(t0, t1) and breathing(t0, t1): the monitor's beats, or the P waves (atria.py)."""
    s = source.stats(t0, t1)
    if s is None or s["rmssd_ms"] is None or s["share_normal"] < 0.8 or s["covered_s"] < 0.85 * (t1 - t0):
        return None
    parts = [source.stats(a, a + 30) for a in np.arange(t0, t1 - 29, 30)]
    parts = [p for p in parts if p and p["rmssd_ms"]]
    ln_sd = float(np.std([np.log(p["rmssd_ms"]) for p in parts], ddof=1)) if len(parts) >= 3 else None
    hr_sd = float(np.std([p["hr"] for p in parts], ddof=1)) if len(parts) >= 3 else None
    breathing = source.breathing(t0, t1)
    return {"hr": round(s["hr"], 1), "rmssd_ms": round(s["rmssd_ms"], 1), "sdnn_ms": round(s["sdnn_ms"], 1),
            "ln_rmssd": round(float(np.log(s["rmssd_ms"])), 3),
            "ln_rmssd_sd": round(max(ln_sd or 0.0, MIN_LN_SD), 3),
            "hr_sd": round(max(hr_sd or 0.0, MIN_HR_SD), 2),
            "breathing": None if breathing is None else round(breathing, 1),
            "beats": s["n"], "share_normal": round(s["share_normal"], 2)}


BASIS_WORDS = {"beats": "the heartbeats", "atria": "the P waves (your sinus node)"}


def score(now: dict, baseline: dict | None, breathing: float | None, ectopic_share: float,
          paced: bool = False, paced_share: float | None = None, basis: str = "beats") -> dict:
    """now: {"hr", "rmssd_ms", "n_normal"} of the last minute. baseline: from
    Monitor.baseline_from(). Returns the score, its words and notes on how far to trust it.

    paced: a pacemaker sets (part of) the rhythm. A paced rhythm is even by design, so its
    beat to beat variation is near zero: read as HRV it would say "much more activated".
    The score then uses the person's own beats only, and is off when there are too few.

    basis: what `now` was read from, "beats" or "atria" (the P waves, with a complete AV
    block and a ventricular pacemaker: the sinus node still follows the nervous system).
    The baseline must come from the same, or the two are not compared."""
    out = {"available": False, "score": None, "level": None, "label": None,
           "hr_delta": None, "rmssd_change_pct": None, "reliable": False, "notes": [],
           "baseline": baseline, "paced_off": False, "basis": basis}
    if paced and (now.get("n_normal", 0) < MIN_NORMAL or (paced_share or 0) > 0.5):
        out["paced_off"] = True
        out["notes"].append("Off while the pacemaker sets the rhythm: paced beats come at the device's interval, "
                            "so heart rate and HRV no longer show how activated you are.")
        return out
    if baseline is not None and baseline.get("basis", "beats") != basis:
        out["notes"].append(f"Your baseline was read from {BASIS_WORDS[baseline.get('basis', 'beats')]}, the last minute "
                            f"from {BASIS_WORDS[basis]}: they can't be compared. Run a resting check, or sit still for 3 minutes.")
        return out
    if baseline is not None and baseline.get("before_profile"):
        out["notes"].append("Your baseline is from before you entered your pacemaker details: run a new resting check.")
    if baseline is None:
        out["notes"].append("No baseline yet: sit still for 3 minutes, or run a resting check.")
        return out
    rate_only = basis == "atria" and now.get("hr") is not None and not (now.get("rmssd_ms") or 0) > 0
    if not rate_only and (now.get("rmssd_ms") is None or now.get("hr") is None or now.get("rmssd_ms") <= 0):
        out["notes"].append("Waiting for a minute of clean beats.")
        return out
    rate = (now["hr"] - baseline["hr"]) / max(baseline["hr_sd"], MIN_HR_SD)
    if rate_only:
        # P waves hidden in every other gap: no two distances in a row, so no RMSSD. The rate alone
        # still says much: it is the sinus node's, which no device sets
        s = float(np.clip(rate, -3, 3))
    else:
        calm = -(np.log(now["rmssd_ms"]) - baseline["ln_rmssd"]) / max(baseline["ln_rmssd_sd"], MIN_LN_SD)
        s = float(np.clip(CALM_WEIGHT * calm + RATE_WEIGHT * rate, -3, 3))
    level = "calmer" if s <= -1 else "baseline" if s < 1 else "raised" if s < 2 else "high"
    out.update(available=True, score=round(s, 2), level=level,
               label={"calmer": "Calmer than your baseline", "baseline": "Like your baseline",
                      "raised": "More activated than your baseline", "high": "Much more activated"}[level],
               hr_delta=round(now["hr"] - baseline["hr"], 1),
               rmssd_change_pct=None if rate_only else round(100 * (now["rmssd_ms"] / np.exp(baseline["ln_rmssd"]) - 1), 0))
    notes, reliable = out["notes"], True
    if rate_only:
        notes.append("From the sinus rate alone: too few P waves in a row were visible for RMSSD (they fall on the "
                     "paced beats). Less certain than with HRV.")
        reliable = False
    if now.get("n_normal", 0) < MIN_NORMAL:
        notes.append("Fewer than 40 clean beats in the last minute: the score jumps.")
        reliable = False
    if ectopic_share > 0.1:
        notes.append("Many extra or unclear beats: HRV is not meaningful with them.")
        reliable = False
    if breathing is not None:
        if breathing < 8:
            notes.append("Slow breathing raises RMSSD by itself, so the score reads calmer than you may be.")
        elif baseline.get("breathing") and abs(breathing - baseline["breathing"]) > 5:
            notes.append(f"You breathe at {breathing:.0f} per minute, the baseline at {baseline['breathing']:.0f}: "
                         "part of the change is the breathing.")
    if now["hr"] - baseline["hr"] > 25:
        notes.append("A heart rate this far above the baseline usually means movement or exercise.")
    out["reliable"] = reliable
    return out
