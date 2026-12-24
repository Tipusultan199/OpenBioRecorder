"""Simulated amplifiers that send over LSL, for trying a set-up without hardware: ``openbiorecorder simulate``.

One stream behaves like NIC2 with an Enobio (exact time stamps from a clock of its own), the other one like OpenSignals
with a biosignalsplux (16-bit counts, a sample counter, time stamps made when the samples arrive).
"""
from __future__ import annotations

import time

import numpy as np

from . import clock
from .sources.lsl import library
from .sources.simulated import EEG_CHANNELS, EMG_CHANNELS, LATENCY, Person, Radio


class Amplifier:
    """One LSL stream with data of the simulated person."""

    def __init__(self, lsl, person: Person, slot: str):
        self.person, self.slot = person, slot
        eeg = slot == "eeg"
        labels = EEG_CHANNELS if eeg else ["nSeq", *EMG_CHANNELS]
        self.rate, self.drift = (500.0, 46e-6) if eeg else (1000.0, -90e-6)
        self.name = "Simulated EEG" if eeg else "OpenSignals"
        info = lsl.StreamInfo(self.name, slot.upper(), len(labels), self.rate, "float32", f"openbiorecorder-simulated-{slot}")
        info.desc().append_child_value("manufacturer", "NeuroElectrics" if eeg else "PLUX")
        channels = info.desc().append_child("channels")
        for label in labels:
            channel = channels.append_child("channel")
            channel.append_child_value("label", label)
            channel.append_child_value("unit", "microvolts" if eeg else "")
            channel.append_child_value("type", slot.upper())
        self.outlet = lsl.StreamOutlet(info)
        self.radio = Radio(np.random.default_rng(), LATENCY[slot], 0.006, 30.0)
        self.start, self.sent = clock.now(), 0
        self.first_stamp = lsl.local_clock() - 100.0

    def send(self) -> None:
        """Sends the samples that have arrived since the last time."""
        true_rate = self.rate * (1 - self.drift)
        n = self.radio.ready(self.start, true_rate)
        if n <= self.sent:
            return
        k = np.arange(self.sent, n)
        self.sent, t = n, self.start + k / true_rate
        self.person.plan(t[-1] + 1.0)
        if self.slot == "eeg":
            values = self.person.eeg(t, len(EEG_CHANNELS))
            self.outlet.push_chunk(values.astype(np.float32).tolist(), self.first_stamp + k[-1] / self.rate)
        else:
            counts = np.round((self.person.emg(t, self.rate, len(EMG_CHANNELS)) / 3.0 + 0.5) * 65536)
            self.outlet.push_chunk(np.column_stack([k % 2 ** 24, np.clip(counts, 0, 65535)]).tolist())


def run(sensors=("eeg", "emg"), seconds: float = 0.0) -> int:
    """Sends until ``seconds`` are over; 0: until Ctrl+C."""
    lsl, person = library(), Person()
    amplifiers = [Amplifier(lsl, person, slot) for slot in sensors]
    for a in amplifiers:
        print(f"Sending {a.name!r} over LSL: {a.rate:g} samples per second")
    print("Press Ctrl+C to stop.", flush=True)
    end = time.monotonic() + seconds if seconds else float("inf")
    try:
        while time.monotonic() < end:
            time.sleep(0.015)
            for a in amplifiers:
                a.send()
    except KeyboardInterrupt:
        pass
    return 0
