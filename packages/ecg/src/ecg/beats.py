"""Find the heartbeats (R peaks) in the clean ECG.

The method follows Pan and Tompkins (1985): keep the 5 to 20 Hz band where the QRS
complex lives, take the slope, square it and average over 120 ms. Every heartbeat
becomes one bump in that feature. A bump counts as a beat when it is clearly above the
level of the noise bumps; both levels are learned as the signal goes by, so the
detector follows a signal that gets weaker or stronger, and learns them again if it
finds no beat for four seconds. The R peak is then looked up in
the clean trace just before the bump.

Like the filters, the detector keeps its state between calls: feeding a recording in
many small chunks finds exactly the same beats as feeding it in one piece. A beat is
reported about 0.3 to 0.5 s after it happened, because the detector has to see what
follows a bump before it can decide.
"""

from collections import deque

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d

from biosignal import Bandpass

QRS_BAND = (5.0, 20.0)   # Hz
AVERAGE_S = 0.12         # s, the moving average over the squared slope
REFRACTORY_S = 0.25      # s, no two beats closer than this (240 beats per minute)
LOOK_BACK_S = 0.20       # s before a bump in which the R peak is looked up
LEARN_S = 2.0            # s of signal used to set the first levels
WEAK_KEPT_S = 3.0        # s, how long a bump that was too small is remembered
STAND_OUT = 3.5          # a beat's bump is at least this many times the usual noise bump
RELEARN_S = 4.0          # s without a beat: the levels no longer fit, learn them again
MISSED_AFTER = 1.66      # times the usual beat distance: look again for a weaker beat


class BeatDetector:
    def __init__(self, fs: float):
        self.fs = fs
        self._band = Bandpass(*QRS_BAND, fs=fs, order=2)
        self._avg = np.ones(max(1, round(AVERAGE_S * fs))) / max(1, round(AVERAGE_S * fs))
        self._r = max(1, round(REFRACTORY_S * fs))
        self._back = max(1, round(LOOK_BACK_S * fs))
        self._learn = round(LEARN_S * fs)
        self.reset()

    def reset(self):
        """Forget everything. Call after a gap in the data."""
        self._band.reset()
        self._prev = None                       # last bandpassed sample, for the slope
        self._avg_zi = np.zeros(len(self._avg) - 1)
        self._clean = np.empty(0)               # the samples still needed, from position _start on
        self._feature = np.empty(0)
        self._start = 0                         # position of _clean[0], counted from the reset
        self._done = 0                          # bumps before this position are decided
        self._signal = self._noise = None       # the learned levels
        self._last = None                       # position of the last beat's bump
        self._quiet_from = 0                    # position of the last beat or the last relearning
        self._rr = deque(maxlen=8)              # the last beat distances, in samples
        self._weak = []                         # bumps since the last beat that were too small
        self._polarity = 0.0                    # > 0: the R peak points up, < 0: down

    def process(self, clean: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Add clean ECG samples. Returns the beats that could be decided now:
        (positions, heights). A position is counted in samples from the last reset, with
        a fraction (the peak usually lies between two samples). The height is how far
        the R peak stands out from the signal around it, in the unit of the input.
        """
        clean = np.asarray(clean, dtype=float)
        if len(clean):
            self._clean = np.concatenate([self._clean, clean])
            self._feature = np.concatenate([self._feature, self._feature_of(clean)])
        return self._decide(len(self._clean) - self._r)

    def flush(self) -> tuple[np.ndarray, np.ndarray]:
        """Decide the last bumps without waiting for more signal. Call at the end of a
        recording or before a reset."""
        return self._decide(len(self._clean))

    # ---- internals ------------------------------------------------------

    def _feature_of(self, clean):
        band = self._band(clean[:, None])[:, 0]
        slope = np.diff(band, prepend=band[0] if self._prev is None else self._prev)
        self._prev = band[-1]
        out, self._avg_zi = signal.lfilter(self._avg, 1.0, slope * slope, zi=self._avg_zi)
        return out

    def _decide(self, upto: int):
        """Decide every bump whose position in the buffer is below `upto`."""
        beats, heights = [], []
        f, total = self._feature, self._start + len(self._feature)
        if self._signal is None:
            if total < self._learn and upto < len(f):
                return np.empty(0), np.empty(0)   # still learning
            first = f[:self._learn]
            if len(first) == 0 or first.max() <= 0:
                return self._trim(upto)
            self._signal, self._noise = self._levels(first)

        lo = self._done - self._start
        if upto > lo:
            # a bump: higher than everything 0.25 s before it, and not lower than what follows
            highest = maximum_filter1d(f, size=2 * self._r + 1, mode="constant", cval=-np.inf)
            rising = np.r_[True, f[1:] > f[:-1]]
            at = np.flatnonzero((f[lo:upto] >= highest[lo:upto]) & rising[lo:upto] & (f[lo:upto] > 0)) + lo
            for i in at:
                pos, height = self._start + int(i), float(f[i])
                if self._last is not None and pos - self._last < self._r:
                    continue
                self._look_again(pos, beats, heights)
                if pos - self._quiet_from > RELEARN_S * self.fs:
                    # e.g. after a burst of noise that pushed the levels far above the beats
                    recent = f[max(0, i - self._learn):i + 1]
                    self._signal, self._noise = self._levels(recent)
                    self._quiet_from = pos
                if height > self._threshold():
                    self._accept(pos, height, beats, heights, weight=0.125)
                else:
                    self._noise = 0.125 * height + 0.875 * self._noise
                    self._weak.append((pos, height))
        self._trim(upto)
        return np.array(beats), np.array(heights)

    @staticmethod
    def _levels(feature):
        """First guess of the beat level and the noise level from two seconds of signal.
        The median is what the signal does between the beats."""
        return 0.25 * float(feature.max()), 1.5 * float(np.median(feature))

    def _threshold(self):
        # The second part keeps noise alone from passing as beats: with no electrode on
        # the skin all bumps are about the same size, and none stands out from the rest.
        return max(self._noise + 0.25 * (self._signal - self._noise), STAND_OUT * self._noise)

    def _look_again(self, pos, beats, heights):
        """A beat is overdue: take the biggest of the bumps that were too small."""
        self._weak = [(p, h) for p, h in self._weak if pos - p <= WEAK_KEPT_S * self.fs]
        if self._last is None or not self._rr or not self._weak:
            return
        if pos - self._last <= MISSED_AFTER * float(np.mean(self._rr)):
            return
        weak = [(p, h) for p, h in self._weak if p - self._last >= self._r and pos - p >= self._r]
        if not weak:
            return
        p, h = max(weak, key=lambda item: item[1])
        if h > max(0.5 * self._threshold(), STAND_OUT * self._noise):
            self._accept(p, h, beats, heights, weight=0.25)

    def _accept(self, pos, height, beats, heights, weight):
        # one huge artifact must not push the level so far up that the next beats are missed
        height = min(height, 4.0 * self._signal)
        self._signal = weight * height + (1 - weight) * self._signal
        if self._last is not None and 0.3 * self.fs <= pos - self._last <= 2.0 * self.fs:
            self._rr.append(pos - self._last)
        self._last = self._quiet_from = pos
        self._weak = [(p, h) for p, h in self._weak if p > pos]
        peak, stands_out = self._r_peak(pos - self._start)
        beats.append(self._start + peak)
        heights.append(stands_out)

    def _r_peak(self, i: int):
        """The R peak in the clean trace, in the 0.2 s before the bump at buffer index i."""
        a, b = max(0, i - self._back), min(len(self._clean), i + 2)
        piece = self._clean[a:b] - np.median(self._clean[a:b])
        if abs(self._polarity) > 3:   # the direction is settled: don't jump to an S wave
            k = int(np.argmax(piece * np.sign(self._polarity)))
        else:
            k = int(np.argmax(np.abs(piece)))
        self._polarity = 0.9 * self._polarity + float(np.sign(piece[k]))
        shift = 0.0
        if 0 < k < len(piece) - 1:   # a parabola through three samples: the peak between them
            left, mid, right = piece[k - 1], piece[k], piece[k + 1]
            bend = left - 2 * mid + right
            if bend != 0:
                shift = float(np.clip(0.5 * (left - right) / bend, -0.5, 0.5))
        return a + k + shift, abs(float(piece[k]))

    def _trim(self, upto: int):
        """Mark everything below `upto` as decided and drop what is no longer needed."""
        self._done = max(self._done, self._start + max(0, upto))
        oldest = min([self._done - self._r - self._learn] + [p for p, _ in self._weak])   # may still become a beat
        keep_from = max(0, oldest - self._start - self._back - 2)
        if keep_from:
            self._clean, self._feature = self._clean[keep_from:], self._feature[keep_from:]
            self._start += keep_from
        return np.empty(0), np.empty(0)
