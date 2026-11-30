"""Settings of the ECG pipeline. configs/ecg.yaml holds the values the hub runs with."""

from dataclasses import dataclass, fields
from pathlib import Path

import yaml


@dataclass(frozen=True)
class EcgConfig:
    channel: int = 1                           # 1 to 8, the board input the ECG lead is on
    bandpass: tuple[float, float] = (0.5, 40.0)  # Hz, for the trace you look at
    bandpass_order: int = 4
    notch: float | None = 50.0                 # Hz, mains hum. None switches it off
    notch_q: float = 30.0
    # What the analysis of a recording points out. None of it is a diagnosis.
    fast_bpm: float = 100.0                    # a heart rate above this for 30 s is listed as fast
    slow_bpm: float = 50.0                     # below this for 30 s is listed as slow
    pause_s: float = 2.0                       # a beat distance of at least this is listed as a pause

    def __post_init__(self):
        if not 1 <= self.channel <= 8:
            raise ValueError(f"channel must be between 1 and 8, got {self.channel}")
        object.__setattr__(self, "bandpass", tuple(float(v) for v in self.bandpass))
        if len(self.bandpass) != 2:
            raise ValueError("bandpass needs two values: [low, high]")
        if not 0 < self.slow_bpm < self.fast_bpm:
            raise ValueError(f"need 0 < slow_bpm < fast_bpm, got {self.slow_bpm:g} and {self.fast_bpm:g}")


def load_config(path) -> EcgConfig:
    """Read an EcgConfig from a YAML file. Keys that are left out keep their default."""
    values = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    known = {f.name for f in fields(EcgConfig)}
    unknown = sorted(set(values) - known)
    if unknown:
        raise ValueError(f"{path}: unknown setting(s) {unknown}. Known: {sorted(known)}")
    return EcgConfig(**values)
