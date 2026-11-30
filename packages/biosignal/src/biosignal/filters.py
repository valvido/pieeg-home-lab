"""Causal filters with memory.

A step is called with an array of shape (samples, channels) and returns the filtered
array of the same shape. It remembers its state, so feeding a signal in chunks gives
exactly the same result as feeding it in one piece. Call reset() after a gap in the data.
"""

import numpy as np
from scipy import signal


class SosFilter:
    """A second order sections filter applied along time, one state per channel."""

    def __init__(self, sos: np.ndarray):
        self.sos = sos
        self._zi = None

    def reset(self):
        self._zi = None

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if len(x) == 0:
            return x.copy()
        if self._zi is None:
            # Start as if the first sample had been the input forever: no jump at the start
            # from the electrode offset, which is far larger than the signal.
            zi = signal.sosfilt_zi(self.sos)
            self._zi = zi[:, :, None] * x[0][None, None, :]
        y, self._zi = signal.sosfilt(self.sos, x, axis=0, zi=self._zi)
        return y


class Bandpass(SosFilter):
    """Butterworth bandpass between low and high (Hz)."""

    def __init__(self, low: float, high: float, fs: float, order: int = 4):
        if not 0 < low < high < fs / 2:
            raise ValueError(f"need 0 < low < high < {fs / 2:g} Hz, got {low:g} and {high:g}")
        super().__init__(signal.butter(order, [low, high], btype="band", fs=fs, output="sos"))
        self.low, self.high, self.fs, self.order = low, high, fs, order


class Notch(SosFilter):
    """Narrow notch at freq (Hz): 50 for European mains, 60 for American."""

    def __init__(self, freq: float, fs: float, q: float = 30.0):
        if not 0 < freq < fs / 2:
            raise ValueError(f"need 0 < freq < {fs / 2:g} Hz, got {freq:g}")
        b, a = signal.iirnotch(freq, q, fs=fs)
        super().__init__(signal.tf2sos(b, a))
        self.freq, self.fs, self.q = freq, fs, q


class Chain:
    """Several steps one after the other."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def reset(self):
        for s in self.steps:
            s.reset()

    def __call__(self, x: np.ndarray) -> np.ndarray:
        for s in self.steps:
            x = s(x)
        return x
