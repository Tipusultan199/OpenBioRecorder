"""Simulated sensors, for trying the program, for training, and for the tests.

One simulated person wears all three sensors: movements show in the EEG (weaker 10 Hz rhythm), in the EMG (bursts) and
in the glasses (gaze shift, head motion). The devices behave like real ones: every device has its own clock, the
samples arrive late and in bursts, and the radio link stalls now and then.
"""
from __future__ import annotations

import threading

import numpy as np

from .. import clock
from ..stream import StreamSpec
from .base import Source, own_labels
from .neon import IMU_CHANNELS, IMU_LEAST_DELAY_MS, IMU_UNITS

EEG_CHANNELS = ["Fz", "C3", "Cz", "C4", "P3", "Pz", "P4", "Oz"]
EMG_CHANNELS = ["Flexor", "Extensor", "Biceps", "Triceps"]
GAZE_CHANNELS = ["x", "y", "worn", "pupil_diameter_left", "pupil_diameter_right",
                 "eyelid_aperture_left", "eyelid_aperture_right"]
READ_S = 0.032              # how often the phone reads the motion sensor of the glasses
_one_person = threading.Lock()
LATENCY = {"eeg": 0.030, "emg": 0.045, "gaze": 0.0, "imu": 0.0}     # constant delays that the sync test should find


class Person:
    """What the simulated person does, as functions of the time ``clock.now()``."""

    def __init__(self, seed: int | None = None):
        self.rng = np.random.default_rng(seed)
        self.lock = threading.Lock()
        self.begin = clock.now() - 60.0
        self.moves: list[tuple[float, float, int]] = []     # start, length, kind
        self.blinks: list[tuple[float, float]] = []
        self.taps: list[float] = []
        self.looks: list[tuple[float, float, float]] = [(self.begin, 800.0, 600.0)]
        self.free = True                                    # moves on its own while no trials are running
        self._until = self.begin
        n = 2 ** 16                                         # noise tables: 1/f for the EEG, white for the EMG
        f = np.fft.rfftfreq(n, 1 / 500.0)
        shape = np.where(f > 0.5, 1 / np.sqrt(np.maximum(f, 0.5)), 0)[:, None]
        pink = np.fft.irfft(shape * np.fft.rfft(self.rng.normal(size=(n, 32)), axis=0), n, axis=0)
        self.pink = pink / pink.std(axis=0)
        self.white = self.rng.normal(size=(n, 16))

    def plan(self, until: float) -> None:
        """Decides what happens up to a moment in the near future."""
        with self.lock:
            while self._until < until:
                a, b = self._until, self._until + 1.0
                if self.rng.random() < 0.28:
                    self.blinks.append((a + self.rng.random(), 0.12 + 0.1 * self.rng.random()))
                last = self.moves[-1] if self.moves else (a - 5.0, 1.0, 0)
                if self.free and a > last[0] + last[1] + 1.5 and self.rng.random() < 0.35:
                    self.moves.append((a + self.rng.random(), 1.0 + 1.5 * self.rng.random(), int(self.rng.integers(4))))
                while self.looks[-1][0] < b:
                    x, y = self.rng.uniform(500, 1100), self.rng.uniform(400, 800)
                    self.looks.append((self.looks[-1][0] + self.rng.uniform(0.25, 0.7), x, y))
                self._until = b
            for things in (self.moves, self.blinks, self.looks):
                del things[:max(0, len(things) - 200)]

    def move(self, start: float, length: float, kind: int) -> None:
        with self.lock:
            self.moves.append((start, length, kind))

    def tap(self, at: float | None = None) -> float:
        """A tap on the glasses, on an EEG electrode and on an EMG electrode at the same time."""
        at = clock.now() + 0.05 if at is None else at
        with self.lock:
            self.taps.append(at)
        return at

    def effort(self, t: np.ndarray, kind: int | None = None) -> np.ndarray:
        """0 at rest, 1 during a movement."""
        out = np.zeros_like(t)
        with self.lock:
            moves = [m for m in self.moves if m[0] < t[-1] and m[0] + m[1] + 1 > t[0]]
        for start, length, k in moves:
            if kind is None or k == kind:
                out = np.maximum(out, np.clip((t - start) / 0.15, 0, 1) * np.clip((start + length - t) / 0.25, 0, 1))
        return out

    def blink(self, t: np.ndarray) -> np.ndarray:
        out = np.zeros_like(t)
        with self.lock:
            blinks = [b for b in self.blinks if b[0] < t[-1] and b[0] + b[1] > t[0]]
        for start, length in blinks:
            inside = (t > start) & (t < start + length)
            out[inside] = np.maximum(out[inside], np.sin(np.pi * (t[inside] - start) / length))
        return out

    def knock(self, t: np.ndarray, tone: float = 35.0) -> np.ndarray:
        """The short ringing that a tap leaves in every signal."""
        out = np.zeros_like(t)
        with self.lock:
            taps = [k for k in self.taps if k < t[-1] and k + 0.3 > t[0]]
        for at in taps:
            after = np.maximum(t - at, 0.0)
            out += np.where(t >= at, np.exp(-after / 0.02) * np.cos(2 * np.pi * tone * after), 0.0)
        return out

    def eeg(self, t: np.ndarray, channels: int) -> np.ndarray:
        """Microvolts."""
        at = (np.round((t - self.begin) * 500).astype(np.int64)) % len(self.pink)
        frontal = np.linspace(1.0, 0.05, channels)
        back = np.linspace(0.4, 1.0, channels)
        rhythm = 14 * (1 - 0.65 * self.effort(t))[:, None] * back * (np.sin(2 * np.pi * 10.2 * t)
                                                                     * (0.7 + 0.3 * np.sin(2 * np.pi * 0.13 * t)))[:, None]
        blink = 90 * self.blink(t)[:, None] * frontal ** 2
        hum = 1.5 * np.sin(2 * np.pi * 60 * t)[:, None]
        return 7 * self.pink[at][:, np.arange(channels) % 32] + rhythm + blink + hum + 180 * self.knock(t)[:, None]

    def emg(self, t: np.ndarray, rate: float, channels: int) -> np.ndarray:
        """Millivolts."""
        at = (np.round((t - self.begin) * rate).astype(np.int64)) % len(self.white)
        gain = np.full((len(t), channels), 0.006)
        for kind in range(4):
            effort = self.effort(t, kind)
            for c in range(channels):
                gain[:, c] += effort * (0.22 if c % 4 == kind else 0.05)
        return gain * self.white[at][:, np.arange(channels) % 16] + 0.7 * self.knock(t)[:, None]

    def gaze(self, t: np.ndarray) -> np.ndarray:
        with self.lock:
            looks = np.array(self.looks)
        i = np.clip(np.searchsorted(looks[:, 0], t, side="right") - 1, 0, len(looks) - 1)
        before = np.maximum(i - 1, 0)
        way = np.clip((t - looks[i, 0]) / 0.04, 0, 1)
        way = way * way * (3 - 2 * way)
        x = looks[before, 1] + way * (looks[i, 1] - looks[before, 1]) + self.rng.normal(0, 1.2, len(t))
        y = looks[before, 2] + way * (looks[i, 2] - looks[before, 2]) + self.rng.normal(0, 1.2, len(t))
        lid = 10.5 * (1 - 0.95 * self.blink(t))
        pupil = 3.6 + 0.25 * np.sin(2 * np.pi * 0.05 * t) + 0.25 * self.effort(t) + self.rng.normal(0, 0.01, len(t))
        return np.column_stack([x, y, np.ones(len(t)), pupil, pupil * 1.02, lid, lid * 0.98])

    def imu(self, t: np.ndarray) -> np.ndarray:
        turn = np.deg2rad(8 * np.sin(2 * np.pi * 0.11 * t) + 6 * self.effort(t))
        speed = np.rad2deg(np.gradient(turn, t)) if len(t) > 1 else np.zeros(len(t))
        noise = self.rng.normal(0, 1, (len(t), 6))
        knock = self.knock(t, 40.0)
        half = turn / 2
        return np.column_stack([0.4 * noise[:, 0], 0.4 * noise[:, 1], speed + 0.4 * noise[:, 2],
                                0.004 * noise[:, 3] + 0.8 * knock, 0.004 * noise[:, 4] - 0.4 * knock,
                                1 + 0.004 * noise[:, 5] + 0.6 * knock, np.cos(half), 0 * half, 0 * half, np.sin(half)])


def person_of(rig) -> Person:
    """All simulated sensors of a rig belong to the same person."""
    with _one_person:
        if getattr(rig, "person", None) is None:
            person = Person(getattr(rig, "seed", None))

            def follow_cues(t: float, kind: str, label: str, task: str) -> None:
                if kind == "trial" and label == "schedule":
                    person.free = False
                elif kind == "trial" and label == "cue":    # the person reacts after about half a second
                    person.move(t + person.rng.uniform(0.35, 0.65), person.rng.uniform(1.2, 1.8),
                                sum(map(ord, task)) % 4)

            rig.listeners.append(follow_cues)
            rig.person = person
        return rig.person


class Radio:
    """When a sample arrives: a constant delay, a random one, and now and then a stall followed by a burst."""

    def __init__(self, rng, delay: float, jitter: float, stall_every: float = 0.0):
        self.rng, self.delay, self.jitter = rng, delay, jitter
        self.stall_every = stall_every
        self.stalled_until = 0.0
        self.next_stall = clock.now() + (rng.exponential(stall_every) if stall_every else np.inf)

    def ready(self, start: float, rate: float) -> int:
        """How many samples of a stream that began at ``start`` have arrived."""
        now = clock.now()
        if now > self.next_stall:
            self.stalled_until = now + self.rng.uniform(0.15, 0.7)
            self.next_stall = self.stalled_until + self.rng.exponential(self.stall_every)
        if now < self.stalled_until:
            return 0
        return max(0, int((now - self.delay - self.rng.exponential(self.jitter) - start) * rate) + 1)


class SimulatedSource(Source):
    """A simulated EEG amplifier, EMG amplifier or eye tracker."""

    def connection(self) -> None:
        {"eeg": self._eeg, "emg": self._emg, "eye": self._eye}[self.slot]()

    def _eeg(self) -> None:
        """Like an Enobio with NIC2: exact stamps from a clock that runs 46 ppm slow, jitter of the wireless link."""
        person, rng = person_of(self.rig), np.random.default_rng(1)
        rate = self.settings.rate or 500.0
        labels = [w for w in self.settings.channels if w.strip()] or EEG_CHANNELS
        spec = StreamSpec("eeg", "EEG", "Simulated EEG", labels, ["µV"] * len(labels), rate, "follow",
                          device={"connection": "simulated"})
        feed = self.open(spec)
        true_rate, start, first_stamp = rate * (1 - 46e-6), clock.now(), clock.now() - 0.2
        radio, sent = Radio(rng, LATENCY["eeg"], 0.006, 25.0), 0
        while not self.stopping.wait(0.008):
            n = radio.ready(start, true_rate)
            if n > sent:
                k = np.arange(sent, n)
                t = start + k / true_rate
                person.plan(t[-1] + 1.0)
                feed.push(first_stamp + k / rate, person.eeg(t, len(labels)))
                sent = n
                self.say("on", "Receiving simulated EEG")

    def _emg(self) -> None:
        """Like a biosignalsplux with OpenSignals: 16-bit counts, a sample counter, stamps made on arrival."""
        person, rng = person_of(self.rig), np.random.default_rng(2)
        rate = self.settings.rate or 1000.0
        labels, remark = own_labels(EMG_CHANNELS, self.settings.channels)
        if remark:
            labels = [w for w in self.settings.channels if w.strip()][:8]
        spec = StreamSpec("emg", "EMG", "Simulated EMG", labels, [""] * len(labels), rate, "grid", counter=True,
                          device={"connection": "simulated", "program": "OpenSignals"})
        feed = self.open(spec)
        true_rate, start = rate * (1 + 90e-6), clock.now()
        radio, sent = Radio(rng, LATENCY["emg"], 0.008, 40.0), 0
        while not self.stopping.wait(0.01):
            n = radio.ready(start, true_rate)
            if n > sent:
                k = np.arange(sent, n)
                t = start + k / true_rate
                person.plan(t[-1] + 1.0)
                counts = np.clip(np.round((person.emg(t, rate, len(labels)) / 3.0 + 0.5) * 65536), 0, 65535)
                now = clock.now()
                feed.push(now - (n - 1 - k) / rate, counts, k, now)
                sent = n
                self.say("on", "Receiving simulated EMG")

    def _eye(self) -> None:
        """Like the Pupil Labs Neon: stamps from the phone, whose clock is measured every few seconds.

        The phone skips some gaze samples. It reads the motion sensor every 32 ms, spreads the three or four new samples
        evenly over that time, and stamps them 17 ms too late.
        """
        person, rng = person_of(self.rig), np.random.default_rng(3)
        device = {"connection": "simulated"}
        gaze = self.open(StreamSpec("gaze", "GAZE", "Simulated gaze", GAZE_CHANNELS,
                                    ["px", "px", "", "mm", "mm", "mm", "mm"], 200.0, "stamps", device=device))
        imu = self.open(StreamSpec("imu", "IMU", "Simulated head motion", IMU_CHANNELS,
                                   IMU_UNITS, 104.0, "stamps",
                                   least_delay_ms=IMU_LEAST_DELAY_MS, device=device))
        events = self.open(StreamSpec("eye_events", "EYE_EVENTS", "Simulated eye events", ["event", "start_s", "end_s"],
                                      ["", "s", "s"], 0.0, "stamps", device=device))
        start = clock.now()
        phone = lambda t: 1.7e9 + (np.asarray(t) - start) * (1 + 15e-6)
        radio, motion_radio = Radio(rng, 0.012, 0.004, 30.0), Radio(rng, 0.003, 0.003)
        sent = {"gaze": 0, "imu": 0, "reads": 0}
        measured, blinked = -np.inf, start
        while not self.stopping.wait(0.01):
            now = clock.now()
            if now - measured > 5.0:
                measured = now
                for feed in (gaze, imu, events):
                    feed.offset(float(now - phone(now)) + rng.normal(0, 3e-4), 1e-3, now)
            n = radio.ready(start, 200.0)
            if n > sent["gaze"]:
                t = start + np.arange(sent["gaze"], n) / 200.0
                sent["gaze"] = n
                t = t[rng.random(len(t)) > 0.08]
                if len(t):
                    person.plan(t[-1] + 1.0)
                    gaze.push(phone(t), person.gaze(t))
            reads = max(sent["reads"], motion_radio.ready(start, 1 / READ_S))
            for end in start + READ_S * np.arange(sent["reads"], reads):
                k = np.arange(sent["imu"], int((end - start) * 104.0 + 1e-6) + 1)
                person.plan(end + 1.0)
                imu.push(phone(end + READ_S * (np.arange(1, len(k) + 1) / len(k) - 1)) + 0.017, person.imu(start + k / 104.0))
                sent["imu"] = k[-1] + 1
            sent["reads"] = reads
            with person.lock:
                done = [b for b in person.blinks if blinked < b[0] + b[1] <= now - 0.05]
            for begin, length in done:
                blinked = max(blinked, begin + length)
                events.push(phone(begin + length), [[4, float(phone(begin)), float(phone(begin + length))]])
            self.say("on", "Receiving simulated gaze and head motion")
