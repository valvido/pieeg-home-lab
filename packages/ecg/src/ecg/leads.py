"""From the eight channels of the board to the twelve leads of a hospital ECG.

With the placement of the dashboard's Placement tab (Mason-Likar, RA on REF, RL on BIAS)
every channel is one electrode measured against the right arm:

    ch1 = LA - RA      ch2 = LL - RA      ch3..ch8 = V1..V6 - RA

The standard leads are differences of electrode potentials, so all twelve follow:

    I   = LA - RA              = ch1
    II  = LL - RA              = ch2
    III = LL - LA              = ch2 - ch1
    aVR = RA - (LA + LL) / 2   = -(ch1 + ch2) / 2
    aVL = LA - (RA + LL) / 2   = ch1 - ch2 / 2
    aVF = LL - (RA + LA) / 2   = ch2 - ch1 / 2
    Vk  = Vk - (RA + LA + LL) / 3   (against Wilson's central terminal)
        = ch(k+2) - (ch1 + ch2) / 3

With the limb electrodes on the torso (Mason-Likar) the limb leads differ a little
from a recording with clips on wrists and ankles: the axis usually turns a few degrees
to the right and the inferior leads (II, III, aVF) get somewhat taller.
"""

import numpy as np

LEADS = ("I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6")
LIMB = LEADS[:6]
CHEST = LEADS[6:]
# Rows and columns of the usual printout: 3 rows of 4 leads
PRINTOUT = (("I", "aVR", "V1", "V4"), ("II", "aVL", "V2", "V5"), ("III", "aVF", "V3", "V6"))

# Each lead as a weighted sum of the 8 channels: leads = channels @ MATRIX.T
MATRIX = np.zeros((12, 8))
MATRIX[0, 0] = 1                       # I
MATRIX[1, 1] = 1                       # II
MATRIX[2, :2] = (-1, 1)                # III
MATRIX[3, :2] = (-0.5, -0.5)           # aVR
MATRIX[4, :2] = (1, -0.5)              # aVL
MATRIX[5, :2] = (-0.5, 1)              # aVF
for k in range(6):                     # V1..V6
    MATRIX[6 + k, :2] = -1 / 3
    MATRIX[6 + k, 2 + k] = 1

# Which channels each lead needs: a lead is only as good as its worst sticker
NEEDS = [tuple(int(c) for c in np.flatnonzero(row)) for row in MATRIX]


def twelve_leads(channels: np.ndarray) -> np.ndarray:
    """channels (samples, 8) in µV, each against RA -> leads (samples, 12), in LEADS order."""
    channels = np.asarray(channels, dtype=float)
    if channels.ndim != 2 or channels.shape[1] < 8:
        raise ValueError(f"need 8 channels, got shape {channels.shape}")
    return channels[:, :8] @ MATRIX.T


def lead_ok(channel_ok) -> list:
    """Which of the 12 leads can be trusted, from which of the 8 channels can."""
    channel_ok = list(channel_ok)
    return [all(channel_ok[c] for c in need) for need in NEEDS]
