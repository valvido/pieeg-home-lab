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


def score(now: dict, baseline: dict | None, breathing: float | None, ectopic_share: float,
          paced: bool = False, paced_share: float | None = None) -> dict:
    """now: {"hr", "rmssd_ms", "n_normal"} of the last minute. baseline: from
    Monitor.baseline_from(). Returns the score, its words and notes on how far to trust it.

    paced: a pacemaker sets (part of) the rhythm. A paced rhythm is even by design, so its
    beat to beat variation is near zero: read as HRV it would say "much more activated".
    The score then uses the person's own beats only, and is off when there are too few."""
    out = {"available": False, "score": None, "level": None, "label": None,
           "hr_delta": None, "rmssd_change_pct": None, "reliable": False, "notes": [],
           "baseline": baseline, "paced_off": False}
    if paced and (now.get("n_normal", 0) < MIN_NORMAL or (paced_share or 0) > 0.5):
        out["paced_off"] = True
        out["notes"].append("Off while the pacemaker sets the rhythm: paced beats come at the device's interval, "
                            "so heart rate and HRV no longer show how activated you are.")
        return out
    if baseline is not None and baseline.get("before_profile"):
        out["notes"].append("Your baseline is from before you entered your pacemaker details: run a new resting check.")
    if baseline is None:
        out["notes"].append("No baseline yet: sit still for 3 minutes, or run a resting check.")
        return out
    if now.get("rmssd_ms") is None or now.get("hr") is None or now.get("rmssd_ms") <= 0:
        out["notes"].append("Waiting for a minute of clean beats.")
        return out
    calm = -(np.log(now["rmssd_ms"]) - baseline["ln_rmssd"]) / max(baseline["ln_rmssd_sd"], MIN_LN_SD)
    rate = (now["hr"] - baseline["hr"]) / max(baseline["hr_sd"], MIN_HR_SD)
    s = float(np.clip(CALM_WEIGHT * calm + RATE_WEIGHT * rate, -3, 3))
    level = "calmer" if s <= -1 else "baseline" if s < 1 else "raised" if s < 2 else "high"
    out.update(available=True, score=round(s, 2), level=level,
               label={"calmer": "Calmer than your baseline", "baseline": "Like your baseline",
                      "raised": "More activated than your baseline", "high": "Much more activated"}[level],
               hr_delta=round(now["hr"] - baseline["hr"], 1),
               rmssd_change_pct=round(100 * (now["rmssd_ms"] / np.exp(baseline["ln_rmssd"]) - 1), 0))
    notes, reliable = out["notes"], True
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
