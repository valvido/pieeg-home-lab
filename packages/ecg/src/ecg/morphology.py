"""The shape of the heartbeat in twelve leads: the average beat and what is measured on it.

A single beat is noisy. Lined up on their R peaks and averaged (the median, so one odd
beat does not count), twenty beats give a clean picture of the beat in every lead. On
that picture the usual points are found, as on a hospital ECG:

    P wave       the atria contract           onset and end
    QRS complex  the ventricles contract      onset and end (the J point)
    T wave       the ventricles recover       peak and end

and from them the intervals (PR, QRS, QT and the heart rate corrected QTc), the
electrical axis in the frontal plane and the size of every wave in every lead.

How the points are found:

  QRS     the spatial velocity (how fast the signal changes in all leads together) is
          high only during the QRS. Onset and end are where it falls below a tenth
          of its peak for 10 ms.
  P       the largest bump in leads II, aVF, V1 and I before the QRS, if it stands out
          from the noise. Onset and end where it falls below a tenth of its height.
  T end   the tangent method: the steepest point on the falling side of the T wave,
          continued as a straight line to the baseline, in the lead with the tallest T.
  baseline the PR segment, just before the QRS.

The median beat is computed from a zero phase filter (forward and backward), so the
ST segment is not bent by the filter, as it would be by the live filter.

None of this is a diagnosis. The numbers are what a doctor would read off the printout;
what they mean depends on the person, and on electrodes that sit where they should.
"""

import numpy as np
from scipy import signal

from ecg.leads import LEADS

SPAN = (-0.40, 0.70)       # s around the R peak kept for the average beat
ALIGN_SAMPLES = 3          # how far a beat may be shifted to line up with the others
FINE_HZ = 1000.0           # the average beat is measured at this rate (1 ms steps)
QRS_FRACTION = 0.10        # of the peak spatial velocity: below it the QRS is over
QUIET_MS = 10.0
P_FRACTION = 0.10
MIN_P_UV = 20.0            # a P wave smaller than this is not claimed
MIN_T_UV = 50.0            # nor a T wave, for the QT
INDEPENDENT = (0, 1, 6, 7, 8, 9, 10, 11)   # I, II, V1..V6: the others follow from I and II
P_LEADS = (1, 5, 6, 0)     # II, aVF, V1, I: where the P wave is usually clearest
T_LEADS = (1, 8, 9, 10, 7, 0)  # II, V3, V4, V5, V2, I


def zero_phase(raw: np.ndarray, fs: float, band=(0.5, 40.0), notch: float | None = 50.0, q: float = 30.0):
    """Filter a window of signal (samples, leads) forward and backward: no delay and no
    bend in the ST segment. For stored or buffered signal only, it needs the future."""
    x = np.asarray(raw, dtype=float)
    x = x - np.median(x, axis=0)
    sos = signal.butter(2, band, btype="band", fs=fs, output="sos")
    x = signal.sosfiltfilt(sos, x, axis=0)
    if notch and notch < fs / 2:
        b, a = signal.iirnotch(notch, q, fs=fs)
        x = signal.filtfilt(b, a, x, axis=0)
    return x


def average_beat(leads: np.ndarray, fs: float, r: np.ndarray) -> tuple[np.ndarray, np.ndarray, int] | None:
    """The median beat (samples, 12), the per lead beat to beat noise (µV, RMS) and the
    number of beats used. r: positions of the R peaks in `leads`, in samples."""
    before, after = round(-SPAN[0] * fs), round(SPAN[1] * fs)
    m = ALIGN_SAMPLES
    wins = []
    for pos in np.asarray(r, dtype=float):
        i = int(round(pos))
        if i - before - m >= 0 and i + after + m <= len(leads):
            wins.append(leads[i - before - m:i + after + m])
    if len(wins) < 3:
        return None
    wins = np.array(wins)                                   # (beats, length + 2m, 12)
    length = before + after
    template = np.median(wins[:, m:m + length], axis=0)
    qrs = slice(before - round(0.06 * fs), before + round(0.08 * fs))
    t_qrs = template[qrs] - template[qrs].mean(axis=0)
    lined = []
    for w in wins:
        scores = []
        for s in range(-m, m + 1):
            piece = w[m + s:m + s + length][qrs]
            scores.append(float(np.sum((piece - piece.mean(axis=0)) * t_qrs)))
        s = int(np.argmax(scores)) - m
        lined.append(w[m + s:m + s + length])
    lined = np.array(lined)
    beat = np.median(lined, axis=0)
    resid = lined - beat
    resid -= resid.mean(axis=1, keepdims=True)              # an offset between beats is not noise
    noise = np.median(np.sqrt(np.mean(resid ** 2, axis=1)), axis=0)
    return beat, noise, len(lined)


def _walk(v, start, step, threshold, quiet, limit):
    """From start, step through v until it stays below threshold for `quiet` samples.
    Returns the quiet sample nearest to start, or None."""
    run, i = 0, start
    while 0 <= i < len(v) and abs(i - start) <= limit:
        if v[i] < threshold:
            run += 1
            if run >= quiet:
                return i - step * (quiet - 1)
        else:
            run = 0
        i += step
    return None


def measure(beat: np.ndarray, fs: float, rr_s: float, noise=None, ok=None) -> dict | None:
    """Points, intervals, axis and amplitudes of a median beat (samples, 12) from
    average_beat(). rr_s: the usual beat distance. noise: per lead noise of the median
    (µV). ok: which leads may be used. Times are in ms from the R peak."""
    up = max(1, round(FINE_HZ / fs))
    fu = fs * up
    x = signal.resample_poly(beat, up, 1, axis=0)
    r0 = round(-SPAN[0] * fu)
    per_ms = fu / 1000.0
    ok = list(ok) if ok is not None else [True] * 12
    ind = [k for k in INDEPENDENT if ok[k]] or list(INDEPENDENT)

    # ---- QRS onset and end from the spatial velocity
    v = np.sqrt(np.sum(np.diff(x[:, ind], axis=0) ** 2, axis=1)) * per_ms   # µV per ms
    near = slice(r0 - int(60 * per_ms), r0 + int(60 * per_ms))
    vmax = float(v[near].max()) if v[near].size else 0.0
    if vmax <= 0:
        return None
    th, quiet = QRS_FRACTION * vmax, max(1, int(QUIET_MS * per_ms))
    busy = np.flatnonzero(v[r0 - int(80 * per_ms):r0 + int(100 * per_ms)] > 0.3 * vmax) + r0 - int(80 * per_ms)
    if not len(busy):
        return None
    onset = _walk(v, int(busy[0]), -1, th, quiet, int(150 * per_ms))
    offset = _walk(v, int(busy[-1]), +1, th, quiet, int(200 * per_ms))
    if onset is None or offset is None or offset <= onset:
        return None
    offset += 1   # v[i] is the step from sample i to i + 1

    # ---- baseline: the PR segment, the flattest 16 ms in the 80 ms before the QRS
    width = max(2, int(16 * per_ms))
    lo_b = max(0, onset - int(80 * per_ms))
    hi_b = max(lo_b + width + 1, onset - int(4 * per_ms))
    calm = np.convolve(v[lo_b:hi_b], np.ones(width) / width, mode="valid")
    a = lo_b + int(np.argmin(calm)) if len(calm) else max(0, onset - width)
    y = x - x[a:a + width].mean(axis=0)

    # ---- P wave
    lo = max(0, onset - int(300 * per_ms), r0 - int((rr_s - 0.45) * fu))
    hi = onset - int(30 * per_ms)
    p = None
    p_leads = [k for k in P_LEADS if ok[k]] or list(P_LEADS)
    if hi - lo > 20 * per_ms:
        ps = np.sqrt(np.mean(y[lo:hi][:, p_leads] ** 2, axis=1))
        k = int(np.argmax(ps))
        peak = float(ps[k])
        floor = MIN_P_UV
        if noise is not None:
            floor = max(floor, 4.0 * float(np.median(np.asarray(noise)[p_leads])))
        if peak > floor and 10 * per_ms <= k <= len(ps) - 3 * per_ms:
            stop = max(P_FRACTION * peak, 0.5 * floor)
            on, off = k, k
            while on > 0 and ps[on] > stop:
                on -= 1
            while off < len(ps) - 1 and ps[off] > stop:
                off += 1
            p = (lo + on, lo + k, lo + off)

    # ---- T wave
    t_lo = offset + int(60 * per_ms)
    t_hi = min(len(y) - 1, r0 + int(min(rr_s - 0.12, SPAN[1] - 0.05) * fu))
    t_end = t_peak = None
    t_amp = np.zeros(12)
    if t_hi - t_lo > 40 * per_ms:
        win = y[t_lo:t_hi]
        at = np.argmax(np.abs(win), axis=0)
        t_amp = win[at, np.arange(12)]
        cand = [k for k in T_LEADS if ok[k]] or list(T_LEADS)
        lead = max(cand, key=lambda k: abs(t_amp[k]))
        if abs(t_amp[lead]) >= MIN_T_UV:
            z = np.sign(t_amp[lead]) * y[:, lead]
            tp = t_lo + int(at[lead])
            stop = min(len(z) - 1, tp + int(250 * per_ms))
            if stop - tp > 3:
                slope = np.diff(z[tp:stop])
                k = int(np.argmin(slope))
                if slope[k] < 0:
                    end = tp + k - z[tp + k] / slope[k]
                    if tp < end < len(z):
                        t_end, t_peak = float(end), tp

    def ms(i):
        return None if i is None else round((i - r0) / per_ms, 1)

    # ---- per lead
    qrs = y[onset:offset]
    j60 = min(len(y) - 1, offset + int((40 if rr_s < 0.6 else 60) * per_ms))
    per_lead = {}
    for k, name in enumerate(LEADS):
        seg = qrs[:, k]
        ir = int(np.argmax(seg))
        r_amp = max(float(seg[ir]), 0.0)
        lowest = float(seg.min())
        if r_amp < max(20.0, 0.1 * -lowest):   # no real R wave: a QS complex
            q_amp, r_amp, s_amp = lowest, 0.0, 0.0
            q_ms = (offset - onset) / per_ms
        else:
            q_amp = min(float(seg[:ir + 1].min()), 0.0)
            s_amp = min(float(seg[ir:].min()), 0.0)
            neg = np.flatnonzero(seg[:ir] >= 0)
            q_ms = (neg[0] if len(neg) else 0) / per_ms if q_amp < 0 else 0.0
        entry = {
            "p_uv": None if p is None else round(float(y[p[0]:p[2] + 1, k][np.argmax(np.abs(y[p[0]:p[2] + 1, k]))]), 1),
            "q_uv": round(q_amp, 1), "q_ms": round(float(q_ms), 1),
            "r_uv": round(r_amp, 1), "s_uv": round(s_amp, 1),
            "qrs_area": round(float(seg.sum() / per_ms), 1),   # µV·ms
            "st_j_uv": round(float(y[offset, k]), 1),
            "st_uv": round(float(y[j60, k]), 1),
            "t_uv": round(float(t_amp[k]), 1),
            "noise_uv": None if noise is None else round(float(noise[k]), 1),
        }
        per_lead[name] = entry

    def axis(i0, i1):
        if i0 is None or i1 is None or i1 <= i0:
            return None
        area = y[int(i0):int(i1)].sum(axis=0)
        if np.hypot(area[0], area[5]) < 1e-6:
            return None
        return round(float(np.degrees(np.arctan2(area[5], area[0]))), 0)

    hr = 60.0 / rr_s
    qt = None if t_end is None else (t_end - onset) / per_ms
    intervals = {
        "rr_ms": round(rr_s * 1000, 0), "hr": round(hr, 1),
        "p_ms": None if p is None else round((p[2] - p[0]) / per_ms, 0),
        "pr_ms": None if p is None else round((onset - p[0]) / per_ms, 0),
        "qrs_ms": round((offset - onset) / per_ms, 0),
        "qt_ms": None if qt is None else round(qt, 0),
        # QT corrected for heart rate: Bazett is the classic, Fridericia holds better
        # away from 60 per minute, so the findings use Fridericia.
        "qtc_bazett_ms": None if qt is None else round(qt / np.sqrt(rr_s), 0),
        "qtc_fridericia_ms": None if qt is None else round(qt / np.cbrt(rr_s), 0),
    }
    return {
        "points_ms": {"p_on": ms(p[0]) if p else None, "p_peak": ms(p[1]) if p else None,
                      "p_off": ms(p[2]) if p else None, "qrs_on": ms(onset), "qrs_off": ms(offset),
                      "t_peak": ms(t_peak), "t_end": ms(t_end), "st": ms(j60)},
        "intervals": intervals,
        "axis_deg": {"p": axis(p[0], p[2]) if p else None, "qrs": axis(onset, offset),
                     "t": axis(offset, t_end if t_end is not None else t_hi)},
        "p_wave": p is not None,
        "leads": per_lead,
    }
