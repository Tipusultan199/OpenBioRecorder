"""Streams: what a sensor sends, and the last seconds of it for the screen."""
from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass, field, fields

import numpy as np

MODALITIES = ("EEG", "EMG", "GAZE", "IMU", "EYE_EVENTS", "OTHER")


def clean_label(text) -> str:
    """A channel name without characters that would break a table."""
    return re.sub(r"\s+", " ", re.sub(r'[,;"\r\n\t]', " ", str(text))).strip()


@dataclass
class StreamSpec:
    """The description of one stream; it is stored in session.json."""
    id: str                         # short name, also the file name: eeg, emg, gaze, imu, eye_events, ...
    modality: str                   # one of MODALITIES
    name: str                       # the name the device or its program gives the stream
    channels: list[str]
    units: list[str] = field(default_factory=list)
    rate: float = 0.0               # samples per second according to the device; 0: irregular
    timing: str = "auto"            # how the time stamps are treated, see clock.py
    latency_ms: float = 0.0         # constant delay of the device, measured with the sync test
    least_delay_ms: float = 0.0     # the shortest time from the sensor to this computer, if it is known
    counter: bool = False           # the device sends its own sample counter
    digits: int = 9                 # digits in the files: 9 keep every 32-bit number exact, 17 every 64-bit number
    device: dict = field(default_factory=dict)

    def __post_init__(self):
        names, seen = [], set()
        for k, label in enumerate(self.channels):
            label = clean_label(label) or f"Ch{k + 1}"
            unique, extra = label, 2
            while unique.lower() in seen:
                unique, extra = f"{label}_{extra}", extra + 1
            seen.add(unique.lower())
            names.append(unique)
        self.channels = names
        units = [clean_label(u) for u in self.units][:len(names)]
        self.units = units + [""] * (len(names) - len(units))
        if self.modality not in MODALITIES:
            self.modality = "OTHER"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "StreamSpec":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


class LiveClock:
    """Even sample times for the screen while the sensors run.

    The files keep the raw times. The exact times are made from them afterwards, with ``clock.align``.
    """

    def __init__(self, rate: float, stamps: bool):
        self.period = 1.0 / rate if rate > 0 else 0.0
        self.stamps = stamps or rate <= 0
        self.count = 0
        self.offset = None
        self.late_since = None
        self.last = 0.0

    def times(self, t_device: np.ndarray, t_arrival: np.ndarray) -> np.ndarray:
        n = len(t_device)
        if self.stamps:
            base = t_device
        else:
            base = (self.count + np.arange(n)) * self.period
            self.count += n
        late, arrived = float(np.min(t_arrival - base)), float(t_arrival[-1])
        if self.offset is None or late <= self.offset:
            self.offset, self.late_since = late, None           # the earliest sample so far shows the clock best
        elif late - self.offset < 0.25:
            self.offset += min(late - self.offset, 1e-3 * max(0.0, arrived - self.last))
            self.late_since = None
        else:                                                   # a stall passes; lost samples or a new clock stay
            self.late_since = self.late_since or arrived
            if arrived - self.late_since > 3.0 or late - self.offset > 30.0:
                self.offset, self.late_since = late, None
        self.last = arrived
        return base + self.offset


class Ring:
    """The last seconds of a stream in memory."""

    def __init__(self, channels: int, size: int):
        self.size = size
        self.t = np.full(size, np.nan)
        self.v = np.full((size, channels), np.nan, np.float32)
        self.count = 0
        self.lock = threading.Lock()

    def add(self, t: np.ndarray, v: np.ndarray) -> None:
        t, v = t[-self.size:], v[-self.size:]
        with self.lock:
            at = np.arange(self.count, self.count + len(t)) % self.size
            self.t[at], self.v[at] = t, v
            self.count += len(t)

    def last(self, seconds: float, until: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Times and values of the last ``seconds``, oldest first."""
        with self.lock:
            n = min(self.count, self.size)
            at = np.arange(self.count - n, self.count) % self.size
            t, v = self.t[at], self.v[at]
        if not n:
            return t, v
        end = float(t[-1]) if until is None else until
        keep = t > end - seconds
        return t[keep], v[keep]
