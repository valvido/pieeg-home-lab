"""Is a pacemaker setting the rhythm, and what kind?

The monitor (monitor.py) collects the evidence over a few minutes; this module weighs it.

    rate floor      the longest beat distance that keeps coming back, at exactly the same
                    length: a heart that is paced at the lower rate sits on it, the person's
                    own rhythm moves with the breath. It gives the lower rate (1000 ms: 60/min).
    P waves alone   the average QRS-T of every beat taken away: what is left holds the P waves
                    wherever they fall. It gives the atrial rate.
    P to QRS        fixed (the device follows the atria: the AV delay), drifting (independent),
                    or no P waves at all with a fast, irregular baseline (atrial fibrillation)
    shape           QRS width, axis and V1 tell where the lead paces: left bundle, His bundle,
                    tip of the right ventricle, or both ventricles (with low confidence)
    rate response   paced beats running above the floor for a while, evenly
    spikes          a one-sample jump in all channels just before the QRS. At 250 samples a
                    second the 0.5 ms pulse is mostly filtered away, so this is a bonus only.

The verdict is "none", "possible" or "likely". Timing alone (an even floor, a round rate)
never makes it more than nothing: some healthy hearts beat very evenly. It needs something
about the beat itself as well (a wide paced shape, independent atria, two shape groups,
spikes).

context() then combines what was found with what the person said about their device
(the pacemaker profile the hub stores). What they entered wins. Every part of the app reads
its interpretation from that one context.
"""

import numpy as np
from scipy import signal

LEVELS = ("none", "possible", "likely")
FLOOR_TOL = 0.008          # s or this share of the interval, whichever is larger
FLOOR_SHARE = 0.30         # at least this share of the beat distances sits on the floor
FLOOR_CV = 0.006           # and they differ less than this from each other
P_SIGMA_S = 0.025          # the P wave the residual is searched for
TEMPLATE_S = (-0.15, 0.55)  # s around the R peak taken away as the beat's QRS-T (at most)
BLANK_S = 0.06              # s around each R peak where no P wave can be seen
PR_RANGE = (0.09, 0.40)    # s, a P wave this long before the R peak may have led to it
AF_UV = 20.0               # µV, fibrillation waves in V1 + II at least this big
AF_SHARE = 0.75            # of the quiet time with fibrillation waves (and no regular P waves)
LOW_ESCAPE_BPM = 45.0      # independent atria and a ventricular rate below this: an escape rhythm
TYPICAL_LOWER = (40.0, 90.0)
MODES = {"VVI": "VVI", "VVIR": "VVI", "VDD": "tracking", "DDD": "tracking", "DDDR": "tracking",
         "AAI": "atrial", "AAIR": "atrial"}
SITE_WORDS = {"lbb": "the left bundle branch area", "his": "the His bundle", "rv": "the tip of the right ventricle",
              "biv": "both ventricles (biventricular)", "septum": "the septum", None: "an unknown place"}


# ---- the rate floor ------------------------------------------------------------

def rate_floor(rr) -> dict | None:
    """rr: plausible beat distances (s) of a few minutes, in order. Returns the floor."""
    rr = np.asarray(rr, dtype=float)
    rr = rr[(rr >= 0.3) & (rr <= 2.5)]
    if len(rr) < 30:
        return None
    ref = float(np.percentile(rr, 97))
    tol = max(FLOOR_TOL, FLOOR_TOL * ref)
    at = np.abs(rr - ref) <= tol
    if not at.any():   # the percentile fell between two distances
        at = np.abs(rr - ref) == np.abs(rr - ref).min()
    floor = float(np.median(rr[at]))
    at = np.abs(rr - floor) <= tol
    cv = float(np.std(rr[at]) / floor) if at.sum() >= 2 else 1.0
    above = float(np.mean((rr > floor + 2 * tol) & (rr < 1.5 * floor)))
    share = float(at.mean())
    even = share >= FLOOR_SHARE and cv < FLOOR_CV and above < 0.03
    return {"rr_s": round(floor, 4), "rate": round(60.0 / floor, 1), "share": round(share, 3),
            "cv": round(cv, 4), "above_share": round(above, 3), "even": bool(even)}


def round_rate(rate: float | None) -> bool:
    """Devices are set in steps of 5 per minute: a floor at exactly 60.0 looks programmed."""
    return rate is not None and abs(rate - 5 * round(rate / 5)) <= 0.4


# ---- the P waves, with the beats taken away ---------------------------------------

def residual(leads: np.ndarray, fs: float, r: list, groups: list, blank: list) -> np.ndarray:
    """leads (samples, 12), r: R peak positions (samples) and their shape group (or None).
    Each group's median QRS-T is taken away from its beats; around beats of no group and
    near every R peak the residual is set to zero. Returns the residual (samples, 12)."""
    out = leads - np.median(leads, axis=0)
    a = round(TEMPLATE_S[0] * fs)
    # the window ends before the next P wave can come, also in the shortest beat distances
    gaps = np.diff(np.sort(np.asarray(r, dtype=float))) / fs
    end = float(np.clip(np.percentile(gaps, 10) - 0.25, 0.35, TEMPLATE_S[1])) if len(gaps) else TEMPLATE_S[1]
    b = round(end * fs)
    taper = np.ones(b - a)
    ramp = round(0.04 * fs)
    taper[-ramp:] = np.linspace(1, 0, ramp)   # no step at either end of the window
    taper[:ramp] = np.linspace(0, 1, ramp)
    by_group: dict = {}
    for pos, g in zip(r, groups):
        i = int(round(pos))
        if g is not None and i + a - 2 >= 0 and i + b + 2 <= len(leads):
            by_group.setdefault(g, []).append(i)
    for g, idx in by_group.items():
        if len(idx) < 3:
            blank += idx
            continue
        def flat(seg):   # without the slow baseline under it: a straight line from its start to its end
            k = max(2, round(0.02 * fs))
            return seg - np.linspace(seg[:k].mean(axis=0), seg[-k:].mean(axis=0), len(seg))

        template = np.median(np.array([flat(out[i + a:i + b]) for i in idx]), axis=0) * taper[:, None]
        qrs = slice(-a - round(0.05 * fs), -a + round(0.08 * fs))
        for i in idx:
            best, err = 0, np.inf
            for s in (-2, -1, 0, 1, 2):
                e = float(np.sum((out[i + a + s:i + b + s][qrs] - template[qrs]) ** 2))
                if e < err:
                    best, err = s, e
            out[i + a + best:i + b + best] -= template
    for pos in list(r) + list(blank):
        i = int(round(pos))
        lo, hi = max(0, i - round(BLANK_S * fs)), min(len(out), i + round(BLANK_S * fs) + 1)
        out[lo:hi] = 0.0
    return out


P_LEADS = (0, 1, 5, 6)   # I, II, aVF, V1


def p_waves(resid: np.ndarray, fs: float) -> np.ndarray:
    """Positions (samples) of the P waves in the residual."""
    # a P-shaped bump minus a wide one: zero in sum, so slow baseline drift gives nothing
    k = np.arange(-round(12 * P_SIGMA_S * fs), round(12 * P_SIGMA_S * fs) + 1) / fs
    narrow, wide = np.exp(-0.5 * (k / P_SIGMA_S) ** 2), np.exp(-0.5 * (k / (4 * P_SIGMA_S)) ** 2)
    kernel = narrow / narrow.sum() - wide / wide.sum()
    matched = np.array([np.convolve(resid[:, j], kernel, mode="same") for j in P_LEADS])
    combined = np.sqrt(np.sum(matched ** 2, axis=0))
    live = combined[combined > 0]
    if len(live) < fs:
        return np.empty(0)
    # the P waves are many and alike: half the height of the tall bumps, and well above the quiet parts
    bumps, props = signal.find_peaks(combined, height=0, distance=max(1, round(0.25 * fs)))
    if not len(bumps):
        return np.empty(0)
    height = max(20.0, 3.0 * float(np.percentile(live, 25)), 0.5 * float(np.percentile(props["peak_heights"], 90)))
    peaks = bumps[props["peak_heights"] >= height]
    # between two samples: the top of a parabola through the peak and its neighbours
    out = peaks.astype(float)
    inner = (peaks > 0) & (peaks < len(combined) - 1)
    k = peaks[inner]
    left, mid, right = combined[k - 1], combined[k], combined[k + 1]
    bend = left - 2 * mid + right
    with np.errstate(invalid="ignore", divide="ignore"):
        shift = np.where(bend != 0, 0.5 * (left - right) / bend, 0.0)
    out[inner] += np.clip(np.nan_to_num(shift), -0.5, 0.5)
    return out


P_MATCH = 0.9      # a P wave must look this much like the average P wave to be timed


def refine_p(resid: np.ndarray, fs: float, peaks) -> np.ndarray:
    """Time each P wave by lining it up with the average of all of them, in leads I, II, aVF
    and V1 together; drop those that don't look like the others (often a P wave on what is
    left of a T wave). For HRV from the P waves (atria.py), where a few ms count."""
    peaks = np.asarray(peaks, dtype=float)
    half, reach = round(0.08 * fs), round(0.03 * fs)
    idx = [int(round(k)) for k in peaks if half + reach <= round(k) < len(resid) - half - reach]
    if len(idx) < 5:
        return np.empty(0)
    leads = resid[:, list(P_LEADS)]
    windows = np.array([leads[i - half:i + half + 1] for i in idx])
    template = np.median(windows, axis=0)
    template = template - template.mean(axis=0)
    norm_t = np.sqrt(np.sum(template ** 2))
    out = []
    for i in idx:
        if not np.all(np.any(leads[i - half - reach:i + half + reach + 1] != 0, axis=1)):
            continue          # partly under a QRS that was blanked: its shape and time are not whole
        scores = []
        for s in range(-reach, reach + 1):
            w = leads[i + s - half:i + s + half + 1]
            w = w - w.mean(axis=0)
            den = np.sqrt(np.sum(w ** 2)) * norm_t
            scores.append(float(np.sum(w * template) / den) if den > 0 else 0.0)
        scores = np.array(scores)
        k = int(np.argmax(scores))
        if scores[k] < P_MATCH:
            continue
        shift = 0.0
        if 0 < k < len(scores) - 1:
            left, mid, right = scores[k - 1], scores[k], scores[k + 1]
            bend = left - 2 * mid + right
            if bend != 0:
                shift = float(np.clip(0.5 * (left - right) / bend, -0.5, 0.5))
        out.append(i + k - reach + shift)
    return np.array(out)


def af_share(resid: np.ndarray, fs: float, r=(), p=()) -> float:
    """The share of the quiet time (after the T wave, before the next QRS, away from the P
    waves found) when V1 and II hold fast waves of 4 to 9 Hz well above the noise: the
    fibrillation waves are there all the time, in a healthy heart that stretch is flat.
    r, p: positions (samples) of the R peaks and of the P waves."""
    x = resid[:, 6] + resid[:, 1]
    live = x != 0
    for pos in r:
        i = int(round(pos))
        live[max(0, i - round(0.10 * fs)):i + round(0.45 * fs)] = False
    for pos in p:
        i = int(round(pos))
        live[max(0, i - round(0.07 * fs)):i + round(0.07 * fs)] = False
    if live.sum() < 3 * fs or fs < 50:
        return 0.0
    band = signal.sosfiltfilt(signal.butter(2, (4, 9), btype="band", fs=fs, output="sos"), x)
    hi = min(25.0, 0.45 * fs)
    noise = signal.sosfiltfilt(signal.butter(2, (12, hi), btype="band", fs=fs, output="sos"), x)
    floor = float(np.sqrt(np.mean(noise[live] ** 2)) * np.sqrt(5.0 / (hi - 12.0)))
    envelope = np.abs(signal.hilbert(band))
    return float(np.mean(envelope[live] > max(4.0 * floor, AF_UV)))


def av_relation(p_t, r_t, fs_window_s: float) -> dict:
    """p_t, r_t: times (s) of the P waves and of the QRS complexes in the same window."""
    p_t, r_t = np.sort(np.asarray(p_t, float)), np.sort(np.asarray(r_t, float))
    out = {"av": None, "av_delay_ms": None, "atrial_rate": None, "p_count": int(len(p_t)), "pr_spread_ms": None,
           "linked_share": None}
    if len(p_t) >= 6:
        pp = np.diff(p_t)
        usual = float(np.median(pp))
        pp = pp[pp < 1.6 * usual]   # a P wave hidden in a QRS doubles a distance
        if len(pp) >= 4 and np.std(pp) / np.mean(pp) < 0.2:
            out["atrial_rate"] = round(60.0 / float(np.median(pp)), 1)
    if len(p_t) < 6 or len(r_t) < 6:
        return out
    prs = []
    for r in r_t:
        k = np.searchsorted(p_t, r - PR_RANGE[0]) - 1
        if k >= 0 and r - p_t[k] <= PR_RANGE[1]:
            prs.append(r - p_t[k])
    linked = len(prs) / len(r_t)
    out["linked_share"] = round(linked, 2)
    v_rate = 60.0 / float(np.median(np.diff(r_t))) if len(r_t) >= 2 else None
    if len(prs) >= 5:
        q25, q50, q75 = np.percentile(prs, [25, 50, 75])
        out["pr_spread_ms"] = round(1000 * (q75 - q25), 0)
        if linked >= 0.7 and q75 - q25 <= 0.025:
            out.update(av="fixed", av_delay_ms=round(1000 * q50, 0))
            return out
    if out["atrial_rate"] and v_rate and abs(out["atrial_rate"] - v_rate) > 0.08 * v_rate:
        out["av"] = "independent"
    elif out["atrial_rate"] and out["pr_spread_ms"] is not None and out["pr_spread_ms"] > 60:
        out["av"] = "independent"
    return out


# ---- the site, from the shape of the paced beats --------------------------------------

def site_of(m: dict | None) -> tuple[str | None, str | None]:
    """Where the lead paces, from measure() of the average paced beat: (site, confidence)."""
    if not m:
        return None, None
    qrs = m["intervals"]["qrs_ms"]
    axis = m["axis_deg"]["qrs"]
    L = m["leads"]
    v1, one = L["V1"], L["I"]
    v1_up = v1["r_uv"] > -min(v1["q_uv"], v1["s_uv"])
    if qrs >= 120 and v1_up and one["qrs_area"] < 0:
        return "biv", "low"
    if qrs >= 140 and axis is not None and axis < -30 and not v1_up:
        return "rv", "medium"
    # a small positive bump at the end of the QRS in V1: the pattern of left bundle pacing
    # (V1 starts negative, ends positive: a Q before the R, "qR")
    if 105 <= qrs < 145 and v1["q_uv"] < -100 and v1["r_uv"] >= 100:
        return "lbb", "medium"
    if qrs < 115:
        return "his", "low"
    return ("rv", "low") if qrs >= 140 else (None, None)


# ---- the verdict -------------------------------------------------------------------

def detect(f: dict) -> dict:
    """f: what the monitor collected (see Monitor._pacing_features)."""
    floor, av, groups = f.get("floor"), f.get("av") or {}, f.get("groups") or []
    out = {"level": "none", "evidence": [], "score": 0, "kind": None, "site": None, "site_confidence": None,
           "lower_rate": None, "lower_rate_interval_ms": None, "av": av.get("av"), "av_delay_ms": None,
           "atrial_rate": av.get("atrial_rate"), "paced_group": None, "rate_response": None,
           "spikes": bool(f.get("spike_share", 0) >= 0.5), "block_without_pacing": False,
           "ventricular_rate": f.get("ventricular_rate"), "af_share": f.get("af_share")}
    if f.get("beats", 0) < 30:
        return out
    timing = structural = 0
    words = out["evidence"]
    even = bool(floor and floor["even"])
    if floor and not even and floor["cv"] < FLOOR_CV and floor["above_share"] < 0.03:
        # with rate response or many own beats, the floor beats are fewer: one shape sitting on it is enough
        even = any(g["at_floor"] >= 0.4 and g["n"] >= 20 for g in groups)
    af = (f.get("af_share") or 0) >= AF_SHARE and not (av.get("atrial_rate") and av["atrial_rate"] < 150)
    if af:
        out["av"] = "af"

    # which shape group the device would be making
    cand = None
    if f.get("spike_group") is not None:
        cand = f["spike_group"]
    elif even:
        cand = max(groups, key=lambda g: g["at_floor"], default={"id": None})["id"]
    elif groups:
        wide = [g for g in groups if (g["width_ms"] or 0) >= 120]
        cand = max(wide, key=lambda g: g["n"])["id"] if wide else None
    group = next((g for g in groups if g["id"] == cand), None)
    out["paced_group"] = cand

    if even and floor["rate"] < TYPICAL_LOWER[0] and not out["spikes"]:
        even = False   # devices are rarely set below 40/min: a floor this low is the heart's own escape rhythm
    if even:
        timing += 1
        words.append(f"The heart never beats slower than {floor['rate']:.0f}/min, and {floor['share']:.0%} of the "
                     "beats come at exactly that distance.")
        if round_rate(floor["rate"]):
            timing += 1
            words.append(f"That floor is a round number, {5 * round(floor['rate'] / 5):.0f}/min, as a device is set.")
    if group and (group["width_ms"] or 0) >= 120:
        structural += 1
        words.append(f"The beats at the floor have a wide QRS, {group['width_ms']:.0f} ms.")
    if even and len(groups) >= 2 and group:
        others = [g for g in groups if g["id"] != cand and g["n"] >= 3
                  and g.get("amp", 1) >= 0.3 * group.get("amp", 1) and g["at_floor"] < 0.5]
        if others:
            structural += 1
            words.append("There are two kinds of beats: one shape at the floor, another that comes sooner.")
    v_rate = f.get("ventricular_rate")
    if out["av"] == "independent" and v_rate:
        if v_rate >= LOW_ESCAPE_BPM or out["spikes"]:
            structural += 1
            words.append("The atria and the ventricles beat independently.")
        else:
            out["block_without_pacing"] = True
    if af and even:
        structural += 1
        words.append("Irregular beats without P waves, and the slowest of them all the same length.")
    if out["spikes"]:
        structural += 2
        words.append("A sharp pulse just before most of these QRS complexes: a pacing spike.")
    if f.get("rate_response"):
        structural += 1
        out["rate_response"] = True
        words.append("For a while the same beats ran faster than the floor, evenly: rate response.")
    elif even:
        out["rate_response"] = False

    score = timing + structural
    out["score"] = score
    if structural >= 1 and score >= 3:
        out["level"] = "likely"
    elif structural >= 1 and score >= 2:
        out["level"] = "possible"
    if out["block_without_pacing"] and out["level"] == "likely":
        out["block_without_pacing"] = False
    if out["level"] == "none":
        return out

    out["kind"] = "af" if af else "tracking" if out["av"] == "fixed" and not even else "VVI"
    if even:
        out["lower_rate"] = floor["rate"]
        out["lower_rate_interval_ms"] = round(floor["rr_s"] * 1000)
    if out["kind"] == "tracking":
        out["av_delay_ms"] = av.get("av_delay_ms")
    site, conf = site_of(f.get("shape", {}).get(cand)) if cand is not None else (None, None)
    out["site"], out["site_confidence"] = site, conf
    return out


# ---- the profile and the context -----------------------------------------------------

PROFILE_FIELDS = {
    "has_pacemaker": (bool, None), "chambers": (str, ("one", "two", "leadless", "three")),
    "lead_position": (str, ("septum", "rv-tip")), "lower_rate": (float, (30, 120)), "upper_rate": (float, (60, 200)),
    "rate_response": (bool, None), "mode": (str, tuple(MODES)), "av_delay_ms": (float, (30, 400)),
    "reason": (str, ("av-block", "sinus-node", "af", "other")), "icd": (bool, None), "model": (str, 80),
}


def clean_profile(raw: dict) -> dict:
    """Only known fields, of the right type and in range; raises ValueError otherwise."""
    if not isinstance(raw, dict):
        raise ValueError("the profile must be an object")
    out = {}
    for key, value in raw.items():
        if key in ("updated_at",):
            continue
        if key not in PROFILE_FIELDS:
            raise ValueError(f"unknown field {key!r}")
        if value is None or value == "":
            out[key] = None
            continue
        kind, rule = PROFILE_FIELDS[key]
        if kind is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        elif kind is float:
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number") from None
            if not rule[0] <= value <= rule[1]:
                raise ValueError(f"{key} must be between {rule[0]} and {rule[1]}")
        else:
            value = str(value).strip()
            if isinstance(rule, tuple) and value not in rule:
                raise ValueError(f"{key} must be one of {list(rule)}")
            if isinstance(rule, int):
                value = value[:rule]
        out[key] = value
    if "has_pacemaker" not in out or out["has_pacemaker"] is None:
        raise ValueError("has_pacemaker is needed")
    return out


def context(det: dict | None, profile: dict | None) -> dict:
    """What was detected and what the person said, in one place. What they said wins."""
    det = det or {"level": "none"}
    has = profile.get("has_pacemaker") if profile else None
    detected = det.get("level") == "likely"
    paced = has is True or (has is None and detected)
    p = profile or {}

    def pick(key, value=None):
        return p.get(key) if p.get(key) is not None else (value if value is not None else det.get(key))

    kind = det.get("kind")
    if p.get("mode"):
        kind = MODES.get(p["mode"], kind)
        if kind == "VVI" and (p.get("reason") == "af" or det.get("av") == "af"):
            kind = "af"
    site = det.get("site")
    if p.get("lead_position") == "rv-tip":
        site = "rv"
    elif p.get("lead_position") == "septum" and site not in ("lbb", "his"):
        site = "septum"
    av = det.get("av")
    if paced and kind == "tracking":
        av = "fixed"
    elif has is True and p.get("reason") == "av-block" and kind != "tracking" and av != "af":
        av = "independent"   # a complete AV block and a device that doesn't follow the atria
    lower = pick("lower_rate")
    out = {
        "paced": bool(paced), "source": "profile" if has is True else "detected" if paced else None,
        "level": det.get("level", "none"), "profile": profile, "detected": det,
        "kind": kind if paced or det.get("level") != "none" else None,
        "site": site, "lower_rate": lower,
        "lower_rate_interval_s": round(60.0 / lower, 3) if lower else None,
        "av": av, "av_delay_ms": pick("av_delay_ms", det.get("av_delay_ms") if av == "fixed" else None),
        "atrial_rate": det.get("atrial_rate"),
        "rate_response": pick("rate_response"),
        "af": av == "af" or p.get("reason") == "af",
        "notes": [],
        "ask": has is None and detected,
        "no_pacemaker_but_evidence": has is False and detected,
    }
    if has is True and det.get("lower_rate") and p.get("lower_rate"):
        if abs(det["lower_rate"] - p["lower_rate"]) > 3 and det.get("level") != "none":
            out["notes"].append(f"Your profile says a lower rate of {p['lower_rate']:.0f}/min, the ECG shows a floor at "
                                f"{det['lower_rate']:.0f}/min. Changed?")
    if has is True and p.get("lead_position") and det.get("site") and det.get("site_confidence") == "medium":
        expect = {"rv-tip": ("rv",), "septum": ("lbb", "his")}[p["lead_position"]]
        if det["site"] not in expect:
            out["notes"].append(f"The shape of the paced beats looks like pacing from {SITE_WORDS[det['site']]}, "
                                f"your profile says {'the tip of the right ventricle' if p['lead_position'] == 'rv-tip' else 'the septum'}.")
    if out["no_pacemaker_but_evidence"]:
        out["notes"].append("You said you have no pacemaker, but the ECG looks as if one sets the rhythm. "
                            "If that is wrong, change it under Pacemaker.")
    return out
