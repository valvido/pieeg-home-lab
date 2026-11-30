"""Breathing, read from the ECG alone (ECG derived respiration, EDR).

Three things in the ECG follow the breath:

  rsa        the heart rate rises on the in breath and falls on the out breath
             (respiratory sinus arrhythmia), strongest in young and relaxed people
  amplitude  the lungs fill with air, which conducts badly, and the heart moves:
             the size of the R wave swings with each breath
  axis       for the same reason the direction of the QRS in the frontal plane swings

Each gives one value per beat. The values of the last minute are put on an even time
grid, and their spectra (each scaled to the same total) are averaged: the peak is the
breathing rate. The share of the spectrum close to that peak says how clear it is.
When the methods agree, the peak is sharp.
"""

import numpy as np
from scipy import signal

GRID_HZ = 4.0
BAND_HZ = (0.08, 0.70)    # 5 to 42 breaths per minute
WINDOW_S = 60.0
MIN_BEATS = 20
PEAK_HZ = 0.03            # how close to the peak counts as "the peak"


def _on_grid(t, values, start, stop):
    grid = np.arange(start, stop, 1.0 / GRID_HZ)
    return grid, np.interp(grid, t, values)


def _spectrum(series):
    x = signal.detrend(series)
    x = x * np.hanning(len(x))
    n = max(1024, 1 << int(np.ceil(np.log2(len(x)))))
    p = np.abs(np.fft.rfft(x, n)) ** 2
    f = np.fft.rfftfreq(n, 1.0 / GRID_HZ)
    return f, p


def breathing(t: np.ndarray, series: dict, now: float, window_s: float = WINDOW_S) -> dict:
    """t: beat times (s). series: name -> one value per beat (NaN where unknown).
    Returns the rate in breaths per minute, how clear it is (0..1), the rate each
    method alone gives, and the breathing curve of the window (scaled to -1..1, 4 Hz)."""
    out = {"rate": None, "clarity": None, "by_method": {}, "wave": [], "wave_hz": GRID_HZ, "source": None}
    t = np.asarray(t, dtype=float)
    keep = t > now - window_s
    if keep.sum() < MIN_BEATS:
        return out
    t = t[keep]
    start, stop = t[0], t[-1]
    if stop - start < 0.6 * window_s:
        return out
    total, used, best = None, 0, None
    for name, values in series.items():
        v = np.asarray(values, dtype=float)[keep]
        good = np.isfinite(v)
        if good.sum() < MIN_BEATS:
            continue
        grid, x = _on_grid(t[good], v[good], start, stop)
        if np.ptp(x) == 0:
            continue
        f, p = _spectrum(x)
        band = (f >= BAND_HZ[0]) & (f <= BAND_HZ[1])
        if p[band].sum() <= 0:
            continue
        p = p / p[band].sum()
        k = int(np.argmax(np.where(band, p, 0)))
        near = band & (np.abs(f - f[k]) <= PEAK_HZ)
        clarity = float(p[near].sum())
        out["by_method"][name] = round(float(f[k] * 60), 1)
        total = p if total is None else total + p
        used += 1
        if best is None or clarity > best[0]:
            best = (clarity, name, x)
    if total is None:
        return out
    total = total / used
    band = (f >= BAND_HZ[0]) & (f <= BAND_HZ[1])
    k = int(np.argmax(np.where(band, total, 0)))
    near = band & (np.abs(f - f[k]) <= PEAK_HZ)
    out["rate"] = round(float(f[k] * 60), 1)
    out["clarity"] = round(float(total[near].sum() / total[band].sum()), 2)
    # the curve: the clearest method, bandpassed around breathing
    clarity, name, x = best
    sos = signal.butter(2, BAND_HZ, btype="band", fs=GRID_HZ, output="sos")
    if len(x) > 30:
        wave = signal.sosfiltfilt(sos, signal.detrend(x))
        scale = np.max(np.abs(wave)) or 1.0
        out["wave"] = np.round(wave / scale, 3).tolist()
        out["source"] = name
    return out


def resonance(t: np.ndarray, rr_s: np.ndarray, now: float, window_s: float = 64.0) -> dict:
    """How much the heart rate swings in one slow, even wave, as in slow paced breathing.

    rsa_bpm    the typical swing of the heart rate with the breath, peak to trough
    resonance  the share (0..1) of the heart rate's variation in 0.04 to 0.4 Hz that
               lies in one narrow peak. Near 1: the heart rate follows a single smooth
               wave, as it does at about six breaths per minute. Near 0: no clear rhythm.
    """
    out = {"rsa_bpm": None, "resonance": None, "peak_per_min": None}
    t, rr = np.asarray(t, dtype=float), np.asarray(rr_s, dtype=float)
    keep = (t > now - window_s) & np.isfinite(rr)
    if keep.sum() < MIN_BEATS or t[keep][-1] - t[keep][0] < 0.6 * window_s:
        return out
    grid, hr = _on_grid(t[keep], 60.0 / rr[keep], t[keep][0], t[keep][-1])
    sos = signal.butter(2, (0.04, 0.5), btype="band", fs=GRID_HZ, output="sos")
    swing = signal.sosfiltfilt(sos, signal.detrend(hr)) if len(hr) > 30 else hr - hr.mean()
    out["rsa_bpm"] = round(float(2 * np.sqrt(2) * np.std(swing)), 1)
    f, p = _spectrum(hr)
    band = (f >= 0.04) & (f <= 0.40)
    if p[band].sum() > 0:
        k = int(np.argmax(np.where(band, p, 0)))
        near = band & (np.abs(f - f[k]) <= 0.015)
        out["resonance"] = round(float(p[near].sum() / p[band].sum()), 2)
        out["peak_per_min"] = round(float(f[k] * 60), 1)
    return out
