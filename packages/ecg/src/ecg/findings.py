"""What a doctor would look at on the ECG, in plain words.

The checks follow the order of a systematic ECG reading: rate, rhythm, the P wave and
PR, the QRS (width, axis, size, Q waves, R wave progression), ST and T, and the QT.
Each finding has a level:

    normal  within the usual range
    note    outside the usual range, often harmless, or a pattern worth knowing about
    check   a pattern a doctor would want to look at on a proper 12 lead ECG

The limits are the usual textbook ones for adults. Nothing here is a diagnosis: home
electrodes move, Mason-Likar placement changes the limb leads, the filters change small
waves, and the same number means different things for different people. If you feel
unwell (chest pain, fainting, a racing heart that does not stop), call a doctor, not
this page.
"""

from ecg.leads import CHEST

NORMAL, NOTE, CHECK = "normal", "note", "check"

# Leads that lie next to each other on the heart: a change in two of the same group counts
GROUPS = {"inferior": ("II", "III", "aVF"), "lateral": ("I", "aVL", "V5", "V6"),
          "septal": ("V1", "V2"), "anterior": ("V3", "V4")}
T_UPRIGHT = ("I", "II", "V3", "V4", "V5", "V6")   # where an inverted T is not expected
Q_IGNORED = ("aVR", "III", "V1")                  # where a Q wave is common in healthy hearts


def item(level, topic, title, detail):
    return {"level": level, "topic": topic, "title": title, "detail": detail}


def rhythm_findings(r: dict, morph: dict | None, cfg) -> list:
    """r: the rhythm summary of monitor.py. morph: measure() of the average beat."""
    out = []
    hr = r.get("hr")
    if hr is None:
        return out
    p = bool(morph and morph["p_wave"])
    pr = morph["intervals"]["pr_ms"] if morph else None
    p_axis = morph["axis_deg"]["p"] if morph else None
    sinus_p = p and p_axis is not None and -30 <= p_axis <= 105
    irregular = r.get("irregularity")

    if hr > cfg.fast_bpm:
        out.append(item(NOTE, "Rate", f"Fast heart rate, {hr:.0f} per minute",
                        "Above 100 at rest is called tachycardia. Normal during exercise, stress, fever or after coffee."))
    elif hr < cfg.slow_bpm:
        out.append(item(NOTE, "Rate", f"Slow heart rate, {hr:.0f} per minute",
                        "Below 50 is called bradycardia. Common in sleep and in trained people."))
    else:
        out.append(item(NORMAL, "Rate", f"Heart rate {hr:.0f} per minute", "Within 50 to 100, the usual resting range."))

    if irregular is not None and irregular > 0.12 and not p:
        out.append(item(CHECK, "Rhythm", "Irregular rhythm without clear P waves",
                        "Beats come at irregular distances and the average beat shows no P wave. This is the pattern of "
                        "atrial fibrillation, but noise and moving electrodes can mimic it. If it persists, see a doctor."))
    elif sinus_p and irregular is not None and irregular > 0.08 and r.get("follows_breath"):
        out.append(item(NORMAL, "Rhythm", "Sinus arrhythmia",
                        "The heart rate rises and falls with the breath. Normal, and strongest in young and relaxed people."))
    elif sinus_p:
        name = "Sinus rhythm" if cfg.slow_bpm <= hr <= cfg.fast_bpm else (
            "Sinus tachycardia" if hr > cfg.fast_bpm else "Sinus bradycardia")
        out.append(item(NORMAL if name == "Sinus rhythm" else NOTE, "Rhythm", name,
                        "Every beat starts with a P wave pointing the usual way: the beat starts in the sinus node."))
    elif morph:
        out.append(item(NOTE, "Rhythm", "P wave not clear",
                        "The average beat shows no clear P wave. Often the signal is too noisy for the small P wave; "
                        "lead II and V1 show it best."))

    n = r.get("counts", {})
    minute = max(r.get("window_s") or 60.0, 1.0) / 60.0
    if n.get("V"):
        per = n["V"] / minute
        level = CHECK if per >= 10 or r.get("pattern") in ("bigeminy", "couplet", "run") else NOTE
        out.append(item(level, "Beats", f"{n['V']} wide, early or differently shaped beat(s) in the last minute",
                        "Beats that look different from the usual one in most leads, often early: the pattern of "
                        "premature ventricular beats (PVCs). A few per hour are common; many, or in pairs, are worth a doctor's look."))
    if n.get("S"):
        out.append(item(NOTE, "Beats", f"{n['S']} early beat(s) of the usual shape in the last minute",
                        "Early beats with a normal QRS: the pattern of premature atrial beats. Common and usually harmless."))
    if r.get("pattern") == "bigeminy":
        out.append(item(CHECK, "Beats", "Bigeminy", "Every second beat is an extra beat."))
    if r.get("pauses"):
        out.append(item(CHECK if r["longest_rr_s"] >= 3.0 else NOTE, "Rhythm",
                        f"Pause of {r['longest_rr_s']:.1f} s",
                        f"No beat for at least {cfg.pause_s:g} s. A missed detection or a loose sticker also looks like this."))

    if pr is not None:
        if pr > 200:
            out.append(item(NOTE, "Conduction", f"Long PR interval, {pr:.0f} ms",
                            "Above 200 ms is called first degree AV block: the signal takes longer from the atria to the "
                            "ventricles. Common in trained people and usually harmless."))
        elif pr < 120:
            out.append(item(NOTE, "Conduction", f"Short PR interval, {pr:.0f} ms",
                            "Below 120 ms. Look for a slurred start of the QRS (delta wave), which a doctor would check."))
        else:
            out.append(item(NORMAL, "Conduction", f"PR interval {pr:.0f} ms", "Within 120 to 200 ms."))
    return out


def shape_findings(m: dict, lead_ok: dict) -> list:
    """Findings from measure() of the average beat. lead_ok: lead name -> usable."""
    out = []
    iv, L = m["intervals"], m["leads"]
    good = [k for k, ok in lead_ok.items() if ok]

    qrs = iv["qrs_ms"]
    if qrs >= 120:
        v1 = L["V1"]
        if lead_ok.get("V1") and v1["r_uv"] > -v1["s_uv"]:
            kind = "right bundle branch block pattern (V1 ends positive)"
        elif lead_ok.get("V1"):
            kind = "left bundle branch block pattern (V1 mostly negative)"
        else:
            kind = "the shape needs V1 to tell more"
        out.append(item(CHECK, "QRS", f"Wide QRS, {qrs:.0f} ms",
                        f"At or above 120 ms the ventricles are activated slowly: {kind}."))
    elif qrs >= 110:
        out.append(item(NOTE, "QRS", f"QRS at the upper edge, {qrs:.0f} ms", "110 to 120 ms: incomplete bundle branch block range."))
    else:
        out.append(item(NORMAL, "QRS", f"QRS {qrs:.0f} ms", "Below 110 ms."))

    ax = m["axis_deg"]["qrs"]
    if ax is not None:
        if -30 <= ax <= 90:
            out.append(item(NORMAL, "Axis", f"QRS axis {ax:+.0f}°", "Within -30° to +90°."))
        elif 90 < ax <= 180:
            out.append(item(NOTE, "Axis", f"Right axis, {ax:+.0f}°",
                            "Common in slim and young people, and with torso electrodes (Mason-Likar)."))
        elif -90 <= ax < -30:
            out.append(item(NOTE, "Axis", f"Left axis, {ax:+.0f}°",
                            "Below -30°. Often harmless; a doctor checks for a left anterior fascicular block."))
        else:
            out.append(item(CHECK, "Axis", f"Extreme axis, {ax:+.0f}°",
                            "Unusual. Check first that LA and RA are not swapped (lead I upside down)."))
        one = L["I"]
        if lead_ok.get("I") and one["qrs_area"] < 0 and one["t_uv"] < 0 and (one["p_uv"] or 0) < 0:
            out.append(item(CHECK, "Electrodes", "Lead I is upside down",
                            "P, QRS and T all point down in lead I: most often the LA and RA stickers are swapped."))

    limb = [L[k]["r_uv"] - min(L[k]["q_uv"], L[k]["s_uv"]) for k in ("I", "II", "III", "aVR", "aVL", "aVF") if k in good]
    chest = [L[k]["r_uv"] - min(L[k]["q_uv"], L[k]["s_uv"]) for k in CHEST if k in good]
    if limb and max(limb) < 500 and (not chest or max(chest) < 1000):
        out.append(item(NOTE, "Voltage", "Low QRS voltage",
                        "Every limb lead below 0.5 mV. Often the stickers or the skin; a doctor checks for fluid around the heart."))
    if all(lead_ok.get(k) for k in ("V1", "V5", "V6")):
        sokolow = -L["V1"]["s_uv"] + max(L["V5"]["r_uv"], L["V6"]["r_uv"])
        if sokolow >= 3500:
            out.append(item(NOTE, "Voltage", f"High QRS voltage, Sokolow-Lyon {sokolow / 1000:.1f} mV",
                            "S in V1 plus R in V5 or V6 at or above 3.5 mV. Common in slim, young and athletic people; "
                            "otherwise doctors check for a thickened heart wall."))

    deep = [k for k in good if k not in Q_IGNORED and L[k]["q_uv"] < -100 and L[k]["r_uv"] > 0
            and -L[k]["q_uv"] > 0.25 * L[k]["r_uv"] and L[k]["q_ms"] >= 30]
    if deep:
        out.append(item(CHECK, "QRS", f"Deep Q waves in {', '.join(deep)}",
                        "Deeper than a quarter of the R wave and at least 30 ms wide. Doctors look for these after a heart attack."))

    if all(lead_ok.get(k) for k in CHEST):
        transition = next((k for k in CHEST if L[k]["r_uv"] >= -L[k]["s_uv"]), None)
        if transition in ("V5", "V6") or transition is None:
            out.append(item(NOTE, "QRS", "Late R wave progression",
                            "The R wave grows bigger than the S only at V5 or later. Often from chest stickers placed too high."))
        elif transition in ("V1", "V2"):
            out.append(item(NOTE, "QRS", f"Early transition at {transition}", "The R wave wins over the S already in V1 or V2."))
        else:
            out.append(item(NORMAL, "QRS", f"R wave transition at {transition}", "The usual place, V3 or V4."))

    # ST: two neighbouring leads, 0.1 mV (0.2 mV in V2 and V3, where it is often raised in healthy men)
    def limit(k):
        return 200 if k in ("V2", "V3") else 100
    up = {g: [k for k in leads if k in good and L[k]["st_uv"] >= limit(k)] for g, leads in GROUPS.items()}
    down = {g: [k for k in leads if k in good and L[k]["st_uv"] <= -50 and k != "aVR"] for g, leads in GROUPS.items()}
    raised = [k for ks in up.values() if len(ks) >= 2 for k in ks]
    lowered = [k for ks in down.values() if len(ks) >= 2 for k in ks]
    if raised:
        out.append(item(CHECK, "ST", f"ST raised in {', '.join(raised)}",
                        "At least 0.1 mV in two neighbouring leads. Often harmless (early repolarisation, common in "
                        "young people), but it is the first thing a doctor checks with chest pain. With chest pain: call emergency services."))
    if lowered:
        out.append(item(NOTE, "ST", f"ST lowered in {', '.join(lowered)}",
                        "At least 0.05 mV below the baseline in two neighbouring leads. Electrode movement and the filters can do this too."))
    if not raised and not lowered:
        out.append(item(NORMAL, "ST", "ST segments level", "No lead group with a clearly raised or lowered ST segment."))

    inverted = [k for k in T_UPRIGHT if k in good and L[k]["t_uv"] < -50]
    if inverted:
        out.append(item(NOTE, "T wave", f"T wave inverted in {', '.join(inverted)}",
                        "In these leads the T wave usually points up. It also turns with posture, breathing fast and electrode position."))

    qtc = iv["qtc_fridericia_ms"]
    if qtc is not None:
        if qtc >= 500:
            out.append(item(CHECK, "QT", f"Long QTc, {qtc:.0f} ms",
                            "At or above 500 ms. Some medicines lengthen the QT; a doctor should know about this value."))
        elif qtc > 460:
            out.append(item(NOTE, "QT", f"QTc at the upper edge, {qtc:.0f} ms",
                            "Above 450 (men) or 460 ms (women) is called long. The end of the T wave is hard to place, so this "
                            "measurement is less certain than the others."))
        elif qtc < 340:
            out.append(item(NOTE, "QT", f"Short QTc, {qtc:.0f} ms", "Below 340 ms is unusual."))
        else:
            out.append(item(NORMAL, "QT", f"QTc {qtc:.0f} ms (Fridericia)", "Within 340 to 460 ms."))
    return out


def signal_findings(lead_ok: dict, channel_ok: list, stickers) -> list:
    bad = [stickers[c] for c, ok in enumerate(channel_ok) if not ok]
    if bad:
        return [item(NOTE, "Signal", f"Unusable: {', '.join(bad)}",
                     "These stickers give no usable signal, so the leads built from them are left out.")]
    return []
