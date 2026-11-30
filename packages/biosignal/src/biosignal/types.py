"""The data that travels between the steps of a pipeline."""

from dataclasses import dataclass

import numpy as np


@dataclass
class Chunk:
    """A run of consecutive samples.

    data   microvolts, shape (samples, channels)
    n      sample numbers from PiEEG Server, shape (samples,). A jump means lost samples.
    fs     sample rate in Hz
    """
    data: np.ndarray
    n: np.ndarray
    fs: float

    def __post_init__(self):
        self.data = np.asarray(self.data, dtype=float)
        if self.data.ndim == 1:
            self.data = self.data[:, None]
        self.n = np.asarray(self.n, dtype=np.int64)
        if len(self.n) != len(self.data):
            raise ValueError(f"{len(self.n)} sample numbers for {len(self.data)} samples")

    def __len__(self) -> int:
        return len(self.data)

    @property
    def continuous(self) -> bool:
        """False if samples are missing inside the chunk."""
        return len(self) < 2 or bool(np.all(np.diff(self.n) == 1))

    def follows(self, last_n) -> bool:
        """True if this chunk starts right after sample number last_n (None: nothing before)."""
        return last_n is None or len(self) == 0 or int(self.n[0]) == last_n + 1
