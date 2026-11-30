"""
Read a recording made by record.py: the CSV and its .json sidecar.
"""

import csv
import json
from pathlib import Path

import numpy as np


def load(path, channel):
    """One channel of a recording as a NumPy array (µV). Skips an incomplete last line."""
    with open(path) as f:
        r = csv.reader(f)
        header = next(r)
        col = header.index(f"ch{channel}")
        values = []
        for row in r:
            if len(row) != len(header):
                continue
            try:
                values.append(float(row[col]))
            except ValueError:
                continue
        return np.array(values)


def sidecar_notes(path):
    """Warnings from the .json sidecar that change how to read the spectrum."""
    side = Path(path).with_suffix(".json")
    if not side.exists():
        return []
    try:
        meta = json.loads(side.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    notes = []
    filtering = str(meta.get("data_filtering", "none"))
    if not filtering.startswith("none"):
        notes.append("recorded WITH PiEEG Server filters, not raw")
    if meta.get("possibly_filtered_samples"):
        notes.append("part of it may be filtered (possibly_filtered_samples in the sidecar)")
    if meta.get("missing_samples"):
        notes.append(f"{meta['missing_samples']} samples missing (connection gaps), the spectrum treats it as continuous")
    return notes
