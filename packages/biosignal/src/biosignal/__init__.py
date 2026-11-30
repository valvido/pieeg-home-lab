"""Signal types and preprocessing steps shared by every project (ECG, EEG, ...).

Every step takes a chunk of samples and keeps its own state between chunks, so the same
code runs on a live stream (many small chunks) and on a recording (one big chunk).
"""

from biosignal.filters import Bandpass, Chain, Notch
from biosignal.types import Chunk

__all__ = ["Bandpass", "Chain", "Chunk", "Notch"]
