"""Analyse a whole ECG recording: ten minutes lying down, or a day of wearing it (Holter).

    report = analyze(raw, fs, cfg)

raw is the ECG channel as recorded (microvolts). The recording runs through the same
pipeline as the live stream, five minutes at a time, so a full day needs little memory.
The report is a plain dict, ready to be stored or sent as JSON:

    duration       how much was recorded, how much is missing or too noisy to use
    heart_rate     mean, lowest and highest (each over 10 s), and when
    rhythm         how many beats do not fit the rhythm around them
    hrv            SDNN, RMSSD, pNN50, Poincaré SD1/SD2, LF/HF (hrv.py), for a long
                   recording also SDANN and the SDNN index over 5 minute pieces
    trend          the heart rate over the recording
    tachogram      every beat distance (short recordings only)
    poincare       each beat distance against the next
    average_beat   the median shape of the normal beats
    events         pauses, early beats, fast and slow episodes
    hourly         the same numbers hour by hour

    pacing         with a pacemaker profile: the lower rate, how many beats and how much time
                   sit at it, and pauses longer than the device allows

One lead and a few simple rules: this describes a recording, it does not diagnose.
A hospital ECG has 12 leads and a cardiologist reading it.

With a pacemaker (the profile saved with the recording) one lead can't tell a paced beat by
its shape, so beats that come at exactly the lower rate interval are counted as paced. HRV
then follows the rule of the live view: from the person's own beats only, and not at all
when the pacemaker sets most of the rhythm. Slow stretches at the lower rate are the
device's setting, not events.
"""

from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
from scipy import signal

from biosignal import Chunk
from ecg.config import EcgConfig
from ecg.hrv import frequency_domain, local_median, normal_intervals, time_domain
from ecg.pacing import rate_floor
from ecg.pipeline import EcgPipeline

VERSION = 2          # raise it when the report changes: stored reports are computed again
BLOCK_S = 300        # s, how much runs through the pipeline at once
WINDOW_S = 5         # s, the signal quality is judged in pieces of this length
BIN_S = 10           # s, heart rate is averaged over this before lowest and highest are taken
EPISODE_BINS = 3     # fast or slow for this many bins in a row (30 s) is an episode
EARLY, LATE = 0.80, 1.05   # an early beat: under 80 % of the usual distance, then a longer one
EVENTS_PER_KIND = 150
BEAT_SPAN = (-0.30, 0.50)  # s around the R peak shown in the average beat


PACED_TOL = 0.015    # a beat distance this close to the lower rate interval counts as paced
OVER_LOWER = 1.10    # a distance this much longer than the lower rate interval: longer than the device allows


def analyze(raw, fs: float, cfg: EcgConfig | None = None, segments: list | None = None,
            start_time: str | None = None, pacemaker: dict | None = None) -> dict:
    """raw       1D array of the ECG channel, one value per recorded sample
    segments   where each run of consecutive samples starts: [{"index": 0, "t": 1711.2}, ...]
               index is the position in raw, t the clock time in seconds. Between two
               segments samples were lost. Left out: one run without gaps.
    start_time ISO time of the first sample, for the hours of the day in `hourly`
    pacemaker  the pacemaker profile (ecg/pacing.py) when the recording was made, or None
    """
    cfg = replace(cfg or EcgConfig(), channel=1)   # raw holds the ECG channel only
    total = len(raw)
    segments = sorted(segments or [{"index": 0}], key=lambda s: s["index"])
    seg_index = np.array([s["index"] for s in segments] + [total])
    seg_time = segment_times(segments, fs)

    # ---- 1. the pipeline: clean signal, beats, and how big the signal is in each window
    win = int(WINDOW_S * fs)
    n_win = -(-total // win) if total else 0
    hi, lo = np.full(n_win, -np.inf), np.full(n_win, np.inf)
    pipeline = EcgPipeline(cfg, fs)
    positions, heights = [], []
    block = int(BLOCK_S * fs)
    for a, b in zip(seg_index[:-1], seg_index[1:]):
        i = int(a)
        while i < b:
            j = int(min(b, (i // block + 1) * block))
            r = pipeline.process(Chunk(np.asarray(raw[i:j], dtype=float), np.arange(i, j), fs))
            positions.append(r.beats), heights.append(r.beat_heights)
            cuts = np.unique(np.r_[0, np.arange(-(-i // win) * win, j, win) - i])
            w = (i + cuts) // win
            hi[w] = np.maximum(hi[w], np.maximum.reduceat(r.clean, cuts))
            lo[w] = np.minimum(lo[w], np.minimum.reduceat(r.clean, cuts))
            i = j
        last, last_heights = pipeline.finish()
        positions.append(last), heights.append(last_heights)
    pos = np.concatenate(positions) if positions else np.empty(0)
    height = np.concatenate(heights) if heights else np.empty(0)
    keep = (pos >= 0) & (pos <= total - 1)
    pos, height = pos[keep], height[keep]

    # ---- 2. which stretches can be trusted
    size = hi - lo
    typical = float(np.median(size)) if n_win else 0.0
    bad = (size < 0.2 * typical) | (size > 4.0 * typical) if typical > 0 else np.ones(n_win, bool)
    beat_win = (pos // win).astype(int)
    seg_of = np.searchsorted(seg_index, pos, side="right") - 1
    t = seg_time[seg_of] + (pos - seg_index[seg_of]) / fs    # s since the start, gaps included
    good_beat = ~bad[beat_win] if len(pos) else np.empty(0, bool)
    pos, t, height, seg_of, beat_win = (x[good_beat] for x in (pos, t, height, seg_of, beat_win))

    recorded_s = total / fs
    elapsed_s = float(seg_time[-1] + (total - seg_index[-2]) / fs) if total else 0.0
    unusable_s = float(bad.sum() * WINDOW_S)
    report = {
        "version": VERSION, "fs": fs, "start_time": start_time,
        "duration": {"recorded_s": round(recorded_s, 1), "elapsed_s": round(elapsed_s, 1),
                     "missing_s": round(max(0.0, elapsed_s - recorded_s), 1),
                     "unusable_s": round(min(unusable_s, recorded_s), 1),
                     "usable_pct": _num(100 * (1 - min(unusable_s, recorded_s) / recorded_s), 1)
                     if recorded_s else None},
        "beats": int(len(pos)), "notes": [],
        "heart_rate": None, "rhythm": None, "hrv": None, "trend": None, "tachogram": None,
        "poincare": None, "average_beat": None, "hourly": [],
        "events": {"counts": {"pause": 0, "early": 0, "fast": 0, "slow": 0, "over_lower_rate": 0},
                   "list": [], "truncated": False},
        "pacing": None,
    }
    if len(pos) < 10:
        report["notes"].append("Too few heartbeats were found to analyse this recording. "
                               "Check the electrodes and the channel in configs/ecg.yaml.")
        return report

    # ---- 3. beat distances
    rr, end = np.diff(t), t[1:]
    bad_before = np.cumsum(bad)
    # usable: both beats in the same run of samples, and no noisy window between them
    usable = (seg_of[1:] == seg_of[:-1]) & (bad_before[beat_win[1:]] == bad_before[beat_win[:-1]])
    normal = normal_intervals(rr, usable)
    counted = usable & (rr >= 0.25) & (rr <= 3.0)    # for the heart rate: every real beat distance
    usual = np.empty_like(rr)
    usual[counted] = local_median(rr[counted])

    # ---- 4. heart rate in 10 s bins
    n_bins = int(elapsed_s // BIN_S) + 1
    in_bin = np.minimum((end // BIN_S).astype(int), n_bins - 1)
    beats_in = np.bincount(in_bin[counted], minlength=n_bins)
    time_in = np.bincount(in_bin[counted], weights=rr[counted], minlength=n_bins)
    with np.errstate(invalid="ignore", divide="ignore"):
        hr_bin = np.where(beats_in >= 3, 60.0 * beats_in / time_in, np.nan)
    if np.isfinite(hr_bin).any():
        low, high = int(np.nanargmin(hr_bin)), int(np.nanargmax(hr_bin))
        report["heart_rate"] = {
            "mean": _num(60.0 * counted.sum() / rr[counted].sum(), 1),
            "min": _num(hr_bin[low], 1), "min_at_s": low * BIN_S,
            "max": _num(hr_bin[high], 1), "max_at_s": high * BIN_S}
    report["trend"] = _trend(hr_bin, beats_in, time_in, elapsed_s)

    # ---- 5. rhythm and HRV
    report["rhythm"] = {"normal_pct": _num(100 * normal.sum() / max(1, usable.sum()), 1),
                        "irregular_beats": int((usable & ~normal).sum())}
    paced = pacemaker is not None and pacemaker.get("has_pacemaker") is True
    lri, regular = None, normal   # regular: for the average beat, paced or not
    if paced:
        report["pacing"] = _pacing(pacemaker, rr, counted)
        lri = report["pacing"]["lower_rate_interval_s"]
        if lri:
            at_lower = counted & (np.abs(rr - lri) <= PACED_TOL * lri)
            own = normal & ~at_lower
            if report["pacing"]["paced_pct"] > 50 or own.sum() < 100:
                normal = np.zeros_like(normal)
                report["pacing"]["hrv_note"] = ("Not meaningful while the pacemaker sets the rhythm: paced beats come "
                                                "at the device's interval.")
            else:
                normal = own
                report["pacing"]["hrv_note"] = ("From your own beats only: beats at the lower rate interval are taken "
                                                "as paced and left out.")
    hrv = time_domain(rr, normal)
    if hrv:
        hrv = {k: (v if k == "n" else _num(v, 1)) for k, v in hrv.items()}
        hrv["frequency"] = _rounded_spectrum(frequency_domain(end, rr, normal)) if elapsed_s <= 3600 else None
        hrv.update(_five_minute_pieces(end, rr, normal, elapsed_s))
    report["hrv"] = hrv
    pairs = np.flatnonzero(normal[:-1] & normal[1:])
    if len(pairs):
        pairs = pairs[np.linspace(0, len(pairs) - 1, min(len(pairs), 2000)).astype(int)]
        report["poincare"] = {"x": _list(rr[pairs] * 1000, 1), "y": _list(rr[pairs + 1] * 1000, 1)}
    if len(rr) <= 5000:
        report["tachogram"] = {"t": _list(end, 2), "rr_ms": _list(np.where(usable, rr * 1000, np.nan), 1),
                               "normal": normal.tolist()}

    # ---- 6. events
    events = []
    for i in np.flatnonzero(usable & (rr >= cfg.pause_s) & (rr <= 10.0)):
        events.append({"type": "pause", "t_s": _num(t[i], 2), "duration_s": _num(rr[i], 2), "value": _num(rr[i], 2)})
    if lri:
        for i in np.flatnonzero(usable & (rr > OVER_LOWER * lri) & (rr < cfg.pause_s) & (rr <= 10.0)):
            events.append({"type": "over_lower_rate", "t_s": _num(t[i], 2), "duration_s": _num(rr[i], 2),
                           "value": _num(rr[i], 2)})
    early = counted[:-1] & counted[1:] & (rr[:-1] < EARLY * usual[:-1]) & (rr[1:] > LATE * usual[:-1])
    for i in np.flatnonzero(early):
        events.append({"type": "early", "t_s": _num(end[i], 2), "duration_s": None,
                       "value": _num(100 * rr[i] / usual[i], 0)})
    slow = cfg.slow_bpm if not lri else min(cfg.slow_bpm, 60.0 / lri - 3)   # at the lower rate is the device's setting
    events += _episodes(hr_bin, cfg.fast_bpm, "fast") + _episodes(hr_bin, slow, "slow")
    events.sort(key=lambda e: e["t_s"])
    counts = report["events"]["counts"]
    listed = []
    for e in events:
        counts[e["type"]] += 1
        if counts[e["type"]] <= EVENTS_PER_KIND:
            listed.append(e)
    report["events"].update(list=listed, truncated=len(listed) < len(events))

    # ---- 7. the rest
    report["hourly"] = _hourly(start_time, elapsed_s, segments, seg_index, seg_time, fs, bad, win,
                               t, end, rr, counted, normal, hr_bin, events)
    report["average_beat"] = _average_beat(raw, fs, pipeline, pos, seg_of, seg_index, regular)
    if report["duration"]["usable_pct"] is not None and report["duration"]["usable_pct"] < 80:
        report["notes"].append("A large part of the recording is too noisy or too flat to use. "
                               "The numbers describe the rest.")
    return report


# ---- pieces of the report --------------------------------------------------

def _pacing(profile: dict, rr, counted) -> dict:
    """The lower rate (from the profile, else from the recording's rate floor), and how many
    beats and how much time sit at it."""
    out = {"profile": profile, "lower_rate": profile.get("lower_rate"), "lower_rate_from": "profile",
           "lower_rate_interval_s": None, "paced_pct": None, "time_at_lower_rate_s": None,
           "time_at_lower_rate_pct": None, "hrv_note": None}
    if out["lower_rate"] is None:
        floor = rate_floor(rr[counted])
        if floor and floor["even"]:
            out.update(lower_rate=floor["rate"], lower_rate_from="recording")
    if not out["lower_rate"] or not counted.any():
        out["lower_rate_from"] = None
        return out
    lri = 60.0 / out["lower_rate"]
    at = counted & (np.abs(rr - lri) <= PACED_TOL * lri)
    seconds = float(rr[at].sum())
    out.update(lower_rate_interval_s=round(lri, 3), paced_pct=_num(100 * at.sum() / counted.sum(), 1),
               time_at_lower_rate_s=_num(seconds, 0), time_at_lower_rate_pct=_num(100 * seconds / rr[counted].sum(), 1))
    return out


def segment_times(segments, fs) -> np.ndarray:
    """When each run starts, in seconds since the first sample. Uses the clock times if
    every run has one and they go forward, otherwise the runs are put end to end."""
    by_index = np.array([s["index"] / fs for s in segments])
    clock = [s.get("t") for s in segments]
    if all(isinstance(c, (int, float)) for c in clock):
        by_clock = np.array(clock, dtype=float) - clock[0]
        if np.all(np.diff(by_clock - by_index) >= -1.0):   # a gap can only add time
            return np.maximum(by_clock, by_index)
    return by_index


def _trend(hr_bin, beats_in, time_in, elapsed_s) -> dict:
    """The heart rate over the recording: 10 s steps up to half an hour, then 1 minute
    steps with the lowest and highest 10 s value of each minute."""
    if elapsed_s <= 1800:
        return {"bin_s": BIN_S, "t": _list(np.arange(len(hr_bin)) * BIN_S, 0), "mean": _list(hr_bin, 1),
                "min": None, "max": None}
    group = 60 // BIN_S
    pad = -len(hr_bin) % group
    shaped = lambda x, fill: np.r_[x, np.full(pad, fill)].reshape(-1, group)
    beats, seconds, hr = shaped(beats_in, 0).sum(1), shaped(time_in, 0.0).sum(1), shaped(hr_bin, np.nan)
    some = np.isfinite(hr).any(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(some & (beats >= 3), 60.0 * beats / seconds, np.nan)
    lowest, highest = np.full(len(hr), np.nan), np.full(len(hr), np.nan)
    lowest[some], highest[some] = np.nanmin(hr[some], axis=1), np.nanmax(hr[some], axis=1)
    return {"bin_s": 60, "t": _list(np.arange(len(hr)) * 60.0, 0), "mean": _list(mean, 1),
            "min": _list(lowest, 1), "max": _list(highest, 1)}


def _episodes(hr_bin, limit, kind) -> list:
    """Stretches of at least 30 s with the heart rate above (fast) or below (slow) the limit."""
    beyond = hr_bin > limit if kind == "fast" else hr_bin < limit
    edges = np.flatnonzero(np.diff(np.r_[False, beyond, False].astype(int)))
    out = []
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a >= EPISODE_BINS:
            extreme = np.max(hr_bin[a:b]) if kind == "fast" else np.min(hr_bin[a:b])
            out.append({"type": kind, "t_s": float(a * BIN_S), "duration_s": float((b - a) * BIN_S),
                        "value": _num(extreme, 1)})
    return out


def _five_minute_pieces(end, rr, normal, elapsed_s) -> dict:
    """SDANN (spread of the 5 minute means) and the SDNN index (mean of the 5 minute
    spreads): the slow and the fast part of the variability over a long recording."""
    out = {"sdann_ms": None, "sdnn_index_ms": None}
    if elapsed_s < 20 * 60:
        return out
    piece = (end[normal] // 300).astype(int)
    nn = rr[normal] * 1000
    count = np.bincount(piece)
    full = np.flatnonzero(count >= 100)
    if len(full) < 4:
        return out
    total, squares = np.bincount(piece, weights=nn), np.bincount(piece, weights=nn * nn)
    mean = total[full] / count[full]
    spread = np.sqrt(np.maximum(0.0, squares[full] / count[full] - mean ** 2) * count[full] / (count[full] - 1))
    return {"sdann_ms": _num(np.std(mean, ddof=1), 1), "sdnn_index_ms": _num(np.mean(spread), 1)}


def _hourly(start_time, elapsed_s, segments, seg_index, seg_time, fs, bad, win,
            t, end, rr, counted, normal, hr_bin, events) -> list:
    """One row per hour: of the day if the start time is known, else since the start."""
    offset, first_label = 0.0, None
    if start_time:
        try:
            began = datetime.fromisoformat(start_time)
            first_label = began.replace(minute=0, second=0, microsecond=0)
            offset = (began - first_label).total_seconds()
        except ValueError:
            pass
    hour_of = lambda seconds: ((np.asarray(seconds) + offset) // 3600).astype(int)
    n_hours = int((elapsed_s + offset) // 3600) + 1

    recorded = np.zeros(n_hours)
    for k in range(len(segments)):   # the seconds each run adds to each hour
        a = seg_time[k] + offset
        b = a + (seg_index[k + 1] - seg_index[k]) / fs
        for h in range(int(a // 3600), min(n_hours - 1, int(b // 3600)) + 1):
            recorded[h] += max(0.0, min(b, (h + 1) * 3600) - max(a, h * 3600))
    bad_at = np.flatnonzero(bad) * win
    seg_of_bad = np.searchsorted(seg_index, bad_at, side="right") - 1
    unusable = np.bincount(np.minimum(hour_of(seg_time[seg_of_bad] + (bad_at - seg_index[seg_of_bad]) / fs),
                                      n_hours - 1), minlength=n_hours) * WINDOW_S
    beat_hour, rr_hour = np.minimum(hour_of(t), n_hours - 1), np.minimum(hour_of(end), n_hours - 1)
    bin_hour = np.minimum(hour_of(np.arange(len(hr_bin)) * BIN_S), n_hours - 1)
    rows = []
    for h in range(n_hours):
        here = rr_hour == h
        hrv = time_domain(rr[here], normal[here])
        seconds = rr[here & counted].sum()
        rates = hr_bin[(bin_hour == h) & np.isfinite(hr_bin)]
        kinds = [e["type"] for e in events if min(n_hours - 1, int((e["t_s"] + offset) // 3600)) == h]
        label = (first_label + timedelta(hours=h)).strftime("%H:%M") if first_label else f"{h} h"
        rows.append({
            "label": label, "start_s": _num(max(0.0, h * 3600 - offset), 0),
            "recorded_min": _num(recorded[h] / 60, 1),
            "usable_pct": _num(100 * (1 - min(1.0, unusable[h] / recorded[h])), 0) if recorded[h] > 0 else None,
            "beats": int((beat_hour == h).sum()),
            "hr_mean": _num(60.0 * (here & counted).sum() / seconds, 1) if seconds > 0 else None,
            "hr_min": _num(rates.min(), 1) if len(rates) else None,
            "hr_max": _num(rates.max(), 1) if len(rates) else None,
            "sdnn_ms": _num(hrv["sdnn_ms"], 1) if hrv else None,
            "rmssd_ms": _num(hrv["rmssd_ms"], 1) if hrv else None,
            "pauses": kinds.count("pause"), "early": kinds.count("early"),
        })
    return rows


def _average_beat(raw, fs, pipeline, pos, seg_of, seg_index, normal, most=200) -> dict | None:
    """The median shape of up to 200 normal beats, spread over the recording. Filtered
    forwards and backwards here, which keeps the shape of the waves (the live filter
    cannot do that: it would have to know the future)."""
    fits = np.flatnonzero(np.r_[False, normal[:-1] & normal[1:], False])   # normal distance before and after
    if len(fits) < 5:
        return None
    fits = fits[np.linspace(0, len(fits) - 1, min(len(fits), most)).astype(int)]
    sos = np.vstack([step.sos for step in pipeline.clean.steps])
    margin, before, after = int(2 * fs), int(round(-BEAT_SPAN[0] * fs)), int(round(BEAT_SPAN[1] * fs))
    search = int(0.05 * fs)
    pieces = []
    for i in fits:
        p = int(round(pos[i]))
        a, b = p - margin, p + margin
        if a < seg_index[seg_of[i]] or b > seg_index[seg_of[i] + 1]:
            continue
        pieces.append(signal.sosfiltfilt(sos, np.asarray(raw[a:b], dtype=float)))
    if len(pieces) < 5:
        return None
    pieces = np.array(pieces)
    near = pieces[:, margin - search:margin + search + 1]
    near = near - np.median(pieces, axis=1, keepdims=True)
    up = np.sign(np.sum(np.take_along_axis(near, np.argmax(np.abs(near), axis=1)[:, None], axis=1))) or 1.0
    peak = margin - search + np.argmax(near * up, axis=1)
    beats = np.array([row[k - before:k + after + 1] for row, k in zip(pieces, peak)])
    shape = np.median(beats, axis=0)
    shape -= np.median(shape[:max(1, int(0.05 * fs))])   # the flat stretch before the P wave is zero
    return {"t_ms": _list(np.arange(-before, after + 1) / fs * 1000, 0), "uv": _list(shape, 1),
            "n": int(len(beats))}


# ---- numbers that JSON accepts ----------------------------------------------

def _num(value, digits):
    return round(float(value), digits) if value is not None and np.isfinite(value) else None


def _list(values, digits) -> list:
    return [_num(v, digits) for v in np.asarray(values, dtype=float)]


def _rounded_spectrum(spectrum):
    if spectrum is None:
        return None
    return {**{k: _num(spectrum[k], 2) for k in ("lf_ms2", "hf_ms2", "lf_hf")},
            "freq_hz": _list(spectrum["freq_hz"], 4), "power_ms2_per_hz": _list(spectrum["power_ms2_per_hz"], 1)}
