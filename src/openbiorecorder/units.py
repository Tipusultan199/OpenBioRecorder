"""Raw numbers of an amplifier as physical units.

A recording always keeps the numbers that the device sent. The conversion happens when the recording is opened.
"""
from __future__ import annotations

import numpy as np

from .stream import StreamSpec


def plux_emg(counts) -> np.ndarray:
    """biosignalsplux EMG sensor: 16-bit counts to millivolts (supply 3 V, gain 1000, range -1.5 to 1.5 mV)."""
    return (np.asarray(counts, float) / 65536.0 - 0.5) * 3.0


def are_counts(values) -> bool:
    """True for raw 16-bit numbers: whole, between 0 and 65535, and swinging around the middle of that range."""
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    if len(v) < 10:
        return False
    v = v[:20000]
    return bool(v.min() >= 0 and v.max() <= 65535 and np.all(v == np.round(v)) and 20000 < np.median(v) < 45000)


def convert(spec: StreamSpec, values: np.ndarray, how: str = "auto") -> tuple[np.ndarray, list[str], str]:
    """Values in physical units, the units, and what was done ("" when nothing was)."""
    if spec.modality != "EMG" or how == "none" or not len(values):
        return values, spec.units, ""
    if how == "plux-emg":
        return plux_emg(values), ["mV"] * len(spec.channels), "biosignalsplux EMG counts to mV"
    plux = spec.device.get("program") == "OpenSignals" or spec.device.get("connection") == "biosignalsplux"
    if plux and not any(u in ("mV", "V", "µV") for u in spec.units) and are_counts(values):
        return plux_emg(values), ["mV"] * len(spec.channels), "biosignalsplux EMG counts to mV"
    return values, spec.units, ""
