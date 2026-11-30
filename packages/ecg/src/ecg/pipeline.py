"""The ECG pipeline. This is the only place that knows the order of the steps.

    raw chunk -> pick the ECG channel -> bandpass -> notch -> beats (R peaks)

Feed it chunks as they arrive from the stream, or a whole recording as one chunk: the
result is the same. What is concluded from the beats (heart rate, HRV, events) is in
analysis.py for a recording and in live.py for the stream.
"""

from dataclasses import dataclass

import numpy as np

from biosignal import Bandpass, Chain, Chunk, Notch
from ecg.beats import BeatDetector
from ecg.config import EcgConfig


@dataclass
class EcgResult:
    """What one chunk turned into.

    n             sample numbers, shape (samples,)
    raw           the ECG channel as recorded, microvolts
    clean         the same samples after the bandpass and the notch
    reset         True if samples were missing before this chunk and the filters started again
    beats         sample numbers of the R peaks decided during this chunk, with a fraction.
                  They lie up to half a second back, so often in an earlier chunk.
    beat_heights  how far each of those R peaks stands out, microvolts
    """
    n: np.ndarray
    raw: np.ndarray
    clean: np.ndarray
    reset: bool
    beats: np.ndarray
    beat_heights: np.ndarray


class EcgPipeline:
    def __init__(self, cfg: EcgConfig, fs: float):
        self.cfg, self.fs = cfg, fs
        steps = [Bandpass(*cfg.bandpass, fs=fs, order=cfg.bandpass_order)]
        if cfg.notch:
            steps.append(Notch(cfg.notch, fs=fs, q=cfg.notch_q))
        self.clean = Chain(*steps)
        self.detector = BeatDetector(fs)
        self._last_n = None
        self._run_n = None   # sample number of the first sample since the last reset

    def process(self, chunk: Chunk) -> EcgResult:
        if chunk.data.shape[1] < self.cfg.channel:
            raise ValueError(f"the ECG is on channel {self.cfg.channel}, "
                             f"but the chunk has {chunk.data.shape[1]} channel(s)")
        gap = not chunk.follows(self._last_n)
        raw = chunk.data[:, self.cfg.channel - 1]
        # each run of consecutive samples on its own: after lost samples the filter memory
        # and the detector's levels no longer fit
        starts = np.flatnonzero(np.diff(chunk.n) != 1) + 1
        clean, beats, heights = [], [], []
        for k, (piece, n) in enumerate(zip(np.split(raw, starts), np.split(chunk.n, starts))):
            if len(piece) == 0:
                continue
            if k or gap:
                self._collect(self.detector.flush(), beats, heights)
                self.clean.reset()
                self.detector.reset()
                self._run_n = None
            if self._run_n is None:
                self._run_n = int(n[0])
            clean.append(self.clean(piece[:, None])[:, 0])
            self._collect(self.detector.process(clean[-1]), beats, heights)
        if len(chunk):
            self._last_n = int(chunk.n[-1])
        return EcgResult(n=chunk.n, raw=raw, clean=np.concatenate(clean) if clean else np.empty(0),
                         reset=gap or not chunk.continuous,
                         beats=np.array(beats), beat_heights=np.array(heights))

    def finish(self) -> tuple[np.ndarray, np.ndarray]:
        """The end of a recording: the last beats (sample numbers, heights), which process()
        was still waiting to decide. The pipeline then starts fresh."""
        beats, heights = [], []
        self._collect(self.detector.flush(), beats, heights)
        self.clean.reset()
        self.detector.reset()
        self._last_n = self._run_n = None
        return np.array(beats), np.array(heights)

    def _collect(self, found, beats, heights):
        positions, stand_out = found
        if len(positions):
            beats.extend(self._run_n + positions)
            heights.extend(stand_out)
