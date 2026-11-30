"""From beat times to heart rate variability (HRV).

rr is the time from one beat to the next, in seconds. Not every interval says something
about the heart's own rhythm: an extra beat, a missed detection or a stretch of noise
gives intervals that would dominate every HRV number. `normal_intervals` marks the ones
that fit their neighbours (the usual name is NN intervals), and the measures use only those.

The measures follow the 1996 Task Force standard (Circulation 93:1043):

    SDNN    spread of the NN intervals: all variability in the recording
    RMSSD   typical change from one beat to the next: the fast, breathing related part
    pNN50   share of neighbouring intervals that differ by more than 50 ms
    LF, HF  power of the interval series at 0.04 to 0.15 Hz and at 0.15 to 0.4 Hz
"""

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

RR_RANGE = (0.3, 2.5)   # s, 200 down to 24 beats per minute: outside this it is not a heartbeat
FIT = 0.20              # an interval may differ this much from the median of its neighbours
LF_BAND, HF_BAND = (0.04, 0.15), (0.15, 0.40)


def local_median(rr: np.ndarray, width: int = 11) -> np.ndarray:
    """The median of each interval and its neighbours: the rhythm it should fit into."""
    return median_filter(np.asarray(rr, dtype=float), size=width, mode="nearest") if len(rr) else np.empty(0)


def normal_intervals(rr: np.ndarray, usable: np.ndarray | None = None) -> np.ndarray:
    """True for the intervals HRV may be computed from. `usable` switches off intervals
    that are known to be wrong for another reason (a gap, noise)."""
    rr = np.asarray(rr, dtype=float)
    ok = (rr >= RR_RANGE[0]) & (rr <= RR_RANGE[1])
    if usable is not None:
        ok &= usable
    if ok.any():
        median = np.empty_like(rr)
        median[ok] = local_median(rr[ok])   # the rhythm is taken from plausible intervals only
        ok[ok] = np.abs(rr[ok] - median[ok]) <= FIT * median[ok]
    return ok


def time_domain(rr: np.ndarray, normal: np.ndarray) -> dict | None:
    """SDNN, RMSSD and pNN50 in the usual units, or None with fewer than 10 normal intervals."""
    nn = np.asarray(rr)[normal]
    if len(nn) < 10:
        return None
    steps = np.diff(rr)[normal[1:] & normal[:-1]] * 1000.0   # only between neighbours that are both normal
    out = {"n": int(len(nn)), "mean_nn_ms": float(nn.mean() * 1000), "mean_hr": float(60.0 / nn.mean()),
           "sdnn_ms": float(nn.std(ddof=1) * 1000), "rmssd_ms": None, "pnn50": None,
           "sd1_ms": None, "sd2_ms": None}
    if len(steps) >= 5:
        out["rmssd_ms"] = float(np.sqrt(np.mean(steps ** 2)))
        out["pnn50"] = float(np.mean(np.abs(steps) > 50.0) * 100)
        # Poincaré plot: spread across (SD1) and along (SD2) the diagonal
        sd1_sq = np.var(steps, ddof=1) / 2
        out["sd1_ms"] = float(np.sqrt(sd1_sq))
        out["sd2_ms"] = float(np.sqrt(max(0.0, 2 * out["sdnn_ms"] ** 2 - sd1_sq)))
    return out


def frequency_domain(times: np.ndarray, rr: np.ndarray, normal: np.ndarray) -> dict | None:
    """LF and HF power (ms²) of the NN interval series, and the spectrum itself.

    times are the times of the beats that end each interval. The series is resampled to
    4 Hz first, because beats do not come at even distances. Needs two minutes of
    mostly normal intervals, otherwise None.
    """
    t, nn = np.asarray(times)[normal], np.asarray(rr)[normal] * 1000.0
    if len(nn) < 60 or t[-1] - t[0] < 120 or normal.mean() < 0.8:
        return None
    fs = 4.0
    even = np.arange(t[0], t[-1], 1 / fs)
    series = signal.detrend(np.interp(even, t, nn))
    f, p = signal.welch(series, fs=fs, nperseg=min(len(series), 1024), window="hann")
    df = f[1] - f[0]

    def power(band):
        return float(p[(f >= band[0]) & (f < band[1])].sum() * df)

    lf, hf = power(LF_BAND), power(HF_BAND)
    shown = f <= 0.5
    return {"lf_ms2": lf, "hf_ms2": hf, "lf_hf": lf / hf if hf > 0 else None,
            "freq_hz": f[shown].tolist(), "power_ms2_per_hz": p[shown].tolist()}
