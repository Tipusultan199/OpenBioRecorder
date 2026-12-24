"""The sync test: measures the constant delay of every device.

Wireless amplifiers need some time before a sample reaches the computer, and no time stamp shows how long. The test
finds out. Hold an EEG electrode, an EMG electrode and the glasses together and tap them with a fingertip 15 to 20
times, about once per second. Every tap is a sharp shock in all sensors at the same moment, so the time between the
shocks in the recording is the delay.

The motion sensor of the glasses is the reference when it is there: its clock is measured against the computer clock.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .session import Session, Stream

LONGEST_S = 0.5             # no device delays its samples by more than this
FEWEST_TAPS = 5
REFERENCES = ("imu", "eeg", "emg")


@dataclass
class Delay:
    stream: str
    taps: int                       # taps found in this stream and in the reference
    delay_ms: float = float("nan")  # later than the reference
    spread_ms: float = float("nan") # typical difference between taps
    latency_ms: float = float("nan")    # the setting that removes the delay


@dataclass
class SyncResult:
    reference: str = ""
    taps: int = 0
    delays: list[Delay] = field(default_factory=list)
    problem: str = ""               # what to do when the test did not work

    @property
    def ok(self) -> bool:
        return not self.problem


def find_taps(t: np.ndarray, v: np.ndarray) -> np.ndarray:
    """The moments of sharp, separate shocks in a signal (samples x channels)."""
    if len(t) < 50:
        return np.empty(0)
    change = np.abs(np.diff(v, axis=0))
    usual = np.maximum(1.4826 * np.median(change, axis=0), np.percentile(change, 90, axis=0) / 3.0)
    good = usual > 0
    if not good.any():
        return np.empty(0)
    score = (change[:, good] / usual[good]).max(axis=1)
    middle = (t[:-1] + t[1:]) / 2.0                         # a shock begins somewhere between two samples
    peaks = np.array([score[(middle >= a) & (middle < a + 0.5)].max(initial=0.0)
                      for a in np.arange(t[0], t[-1], 0.5)])
    limit = max(8.0, 0.25 * float(np.percentile(peaks, 95)))
    taps, last = [], -np.inf
    for i in np.flatnonzero(score > limit):
        if middle[i] - last > 0.35:
            here = slice(max(0, i - 3), int(np.searchsorted(middle, middle[i] + 0.05)))
            top = float(score[here].max())
            taps.append(middle[here][int(np.argmax(score[here] > 0.25 * top))])
        last = middle[i]                                    # the ringing after a tap is not a new tap
    return np.array(taps)


def _shock_signal(stream: Stream) -> np.ndarray:
    if stream.spec.modality == "IMU":
        acc = [k for k, c in enumerate(stream.spec.channels) if c.lower().startswith("acc")]
        if acc:
            return stream.values[:, acc]
    return stream.values


def measure(session: Session) -> SyncResult:
    """The delays between the sensors of a sync test recording."""
    found = {}
    for name in REFERENCES:
        stream = session.streams.get(name)
        if stream is not None and len(stream.times):
            found[name] = find_taps(stream.times, _shock_signal(stream))
    result = SyncResult()
    if len(found) < 2:
        result.problem = "The sync test needs at least two sensors: EEG, EMG or the glasses with their motion sensor."
        return result
    result.reference = next(name for name in REFERENCES if name in found)
    reference = found[result.reference]
    result.taps = len(reference)
    if len(reference) < FEWEST_TAPS:
        result.problem = (f"Only {len(reference)} taps were found in {result.reference.upper()}. "
                          "Tap 15 to 20 times, sharply, about once per second, and hold still in between.")
        return result
    for name, taps in found.items():
        if name == result.reference:
            continue
        # every pair of taps votes for a delay; the right delay gets the most votes
        differences = (taps[:, None] - reference[None, :]).ravel() if len(taps) else np.empty(0)
        differences = differences[np.abs(differences) < LONGEST_S]
        if len(differences):
            votes = np.array([(np.abs(differences - d) < 0.012).sum() for d in differences])
            middle = float(np.median(differences[np.abs(differences - differences[int(votes.argmax())]) < 0.012]))
            matched = differences[np.abs(differences - middle) < 0.02]
        else:
            matched = differences
        one = Delay(name, len(matched))
        if len(matched) >= FEWEST_TAPS:
            one.delay_ms = 1000.0 * float(np.median(matched))
            one.spread_ms = 1000.0 * 1.4826 * float(np.median(np.abs(matched - np.median(matched))))
            one.latency_ms = round(session.streams[name].spec.latency_ms + one.delay_ms, 1)
        result.delays.append(one)
    bad = [d.stream.upper() for d in result.delays if not d.taps >= FEWEST_TAPS]
    if bad:
        result.problem = (f"The taps do not show clearly in {' and '.join(bad)}. Tap directly on the electrode, "
                          "and keep the muscles relaxed.")
    return result


def describe(result: SyncResult) -> str:
    """The result in words."""
    lines = []
    for d in result.delays:
        if d.taps >= FEWEST_TAPS:
            side = "after" if d.delay_ms >= 0 else "before"
            lines.append(f"{d.stream.upper()} arrives {abs(d.delay_ms):.1f} ms {side} {result.reference.upper()} "
                         f"({d.taps} taps, spread {d.spread_ms:.1f} ms): set latency_ms = {d.latency_ms:.1f}")
    if lines and result.reference == "imu":
        lines.append("Between EEG and EMG this is right to about 3 ms, compared with the glasses to about 5 ms.")
    if result.problem:
        lines.append(result.problem)
    return "\n".join(lines)
