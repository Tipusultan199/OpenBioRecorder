"""The rig: all connected sensors, and the recording.

    from openbiorecorder import Rig, Study

    study = Study.load("my_study.toml")
    with Rig(study) as rig:
        rig.wait_ready()
        rig.start("P01")
        rig.mark("something happened")
        folder = rig.stop()
"""
from __future__ import annotations

import shutil
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from . import __version__, clock, quality, system
from .recorder import SessionWriter
from .sources import make_source
from .stream import LiveClock, Ring, StreamSpec
from .study import SLOT_NAMES, SLOTS, Study

KEEP_S = 40.0                       # seconds of data in memory for the screen and the checks
FORMAT_VERSION = 1
MAIN = {"eeg": "EEG", "emg": "EMG", "eye": "GAZE"}      # the stream that shows that a sensor is there


class Feed:
    """The way of one stream from its sensor into memory and into the files."""

    def __init__(self, rig: "Rig", slot: str, spec: StreamSpec):
        self.rig, self.slot, self.spec = rig, slot, spec
        self.ring = Ring(len(spec.channels), int(max(300, min(spec.rate or 50.0, 20000.0) * KEEP_S)))
        self.live = LiveClock(spec.rate, stamps=spec.timing in ("stamps", "follow"))
        self.connected = True
        self.count = 0              # samples since the program started
        self.missed = 0             # samples that the counter of the device shows as lost
        self.last_arrival = -np.inf
        self.last_offset = None     # (t_host, offset, uncertainty)
        self._arrivals: deque = deque(maxlen=4000)
        self._next = None

    def push(self, t_device, values, seq=None, t_arrival=None) -> None:
        """One chunk: time stamps (n), values (n x channels) and, if there is one, the device's counter (n)."""
        t_device = np.atleast_1d(np.asarray(t_device, float))
        n = len(t_device)
        if not n:
            return
        values = np.asarray(values, float).reshape(n, -1)
        if values.shape[1] != len(self.spec.channels):
            raise ValueError(f"{self.spec.name} sent {values.shape[1]} channels instead of {len(self.spec.channels)}")
        t_arrival = np.array(np.broadcast_to(np.asarray(clock.now() if t_arrival is None else t_arrival, float), (n,)))
        if seq is not None:
            seq = np.asarray(seq, float)
            steps = np.diff(seq, prepend=seq[0] - 1 if self._next is None else self._next - 1)
            jumps = steps[(steps > 1) & (steps < 1e6)]
            self.missed += int(jumps.sum() - len(jumps))
            self._next = float(seq[-1]) + 1
        writer = self.rig.writer
        if writer is not None:
            writer.data(self.spec.id, t_device, t_arrival, values, seq)
        self.ring.add(self.live.times(t_device, t_arrival), values)
        self.count += n
        self.last_arrival = float(t_arrival[-1])
        self._arrivals.append((self.last_arrival, n))
        self.connected = True

    def offset(self, offset_s: float, uncertainty_s: float = 0.0, t_host: float | None = None) -> None:
        """A new measurement of: computer clock minus the clock of the time stamps."""
        self.last_offset = (clock.now() if t_host is None else t_host, float(offset_s), float(uncertainty_s))
        writer = self.rig.writer
        if writer is not None:
            writer.offset(self.spec.id, *self.last_offset)

    def rate_now(self, seconds: float = 5.0) -> float:
        """Samples per second that really arrived."""
        items = [a for a in list(self._arrivals) if a[0] > clock.now() - seconds]
        if len(items) < 3 or items[-1][0] - items[0][0] < 0.5:
            return 0.0
        return sum(n for _, n in items[1:]) / (items[-1][0] - items[0][0])


class Rig:
    """Connects the sensors of a study and records them together."""

    def __init__(self, study: Study | None = None):
        self.study = study or Study()
        self.sources: dict = {}
        self.feeds: dict[str, Feed] = {}
        self.writer: SessionWriter | None = None
        self.folder: Path | None = None
        self.started = 0.0                      # clock.now() at the start of the recording
        self.log: deque = deque(maxlen=300)     # (t_host, wall time, place, state, text)
        self.recent: deque = deque(maxlen=500)  # events for the screen: (t_host, kind, label, was it recorded)
        self.listeners: list = []               # called with (t_host, kind, label, task) for every event
        self._markers = None
        self._awake = system.Awake()
        self._lock = threading.RLock()

    def __enter__(self) -> "Rig":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # ------------------------------------------------------------------------------------------------- the sensors
    def connect(self, *slots: str) -> None:
        """Connects the sensors that the study uses, or only the ones that are named."""
        with self._lock:
            for slot in slots or self.study.used:
                self.disconnect(slot)
                self.sources[slot] = make_source(self, slot, self.study.sensor(slot))
                self.sources[slot].start()
        self.listen()

    def disconnect(self, *slots: str) -> None:
        with self._lock:
            sources = [(slot, self.sources.pop(slot)) for slot in slots or list(self.sources) if slot in self.sources]
        for _, source in sources:
            source.stop()
        for slot, source in sources:
            source.join(timeout=8.0)
            with self._lock:
                for key in [k for k, feed in self.feeds.items() if feed.slot == slot]:
                    del self.feeds[key]

    def listen(self) -> None:
        """Starts or ends receiving the LSL markers of other programs, as the study says."""
        with self._lock:
            wanted = self.study.recording.lsl_markers
            if wanted and self._markers is None:
                from .sources.lsl import MarkerListener
                self._markers = MarkerListener(self)
                self._markers.start()
            elif not wanted and self._markers is not None:
                self._markers.stop()
                self._markers = None

    def open(self, slot: str, spec: StreamSpec) -> Feed:
        """Called by a source: a stream begins, or begins again after the connection was lost."""
        with self._lock:
            old = self.feeds.get(spec.id)
            if old is not None and old.spec.channels == spec.channels and old.spec.rate == spec.rate:
                old.connected = True
                old.live = LiveClock(spec.rate, stamps=spec.timing in ("stamps", "follow"))
                return old
            if old is not None and self.writer is not None:         # other channels than before: a new file
                k = 2
                while f"{spec.id}_{k}" in self.feeds:
                    k += 1
                spec.id = f"{spec.id}_{k}"
            feed = self.feeds[spec.id] = Feed(self, slot, spec)
            if self.writer is not None:
                self.writer.add_stream(spec)
            return feed

    def wait_ready(self, timeout: float = 30.0) -> bool:
        """Waits until every sensor in use sends data."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.sources and all(self.sending(slot) for slot in self.sources):
                return True
            time.sleep(0.05)
        return False

    def sending(self, slot: str) -> bool:
        """True when this sensor has sent data in the last second and a half. For an eye tracker the gaze counts."""
        return any(feed.slot == slot and feed.spec.modality == MAIN[slot]
                   and clock.now() - feed.last_arrival < 1.5 for feed in list(self.feeds.values()))

    def note(self, place: str, state: str, text: str) -> None:
        """A message for the log. A sensor that is lost or comes back while recording is also stored as an event."""
        name = SLOT_NAMES.get(place, place)
        self.log.append((clock.now(), datetime.now().strftime("%H:%M:%S"), name, state, text))
        if self.writer is not None and place in SLOTS and state in ("on", "problem", "connecting"):
            self.event(clock.now(), "system", f"{name}: {text}")

    # ------------------------------------------------------------------------------------------------- recording
    @property
    def recording(self) -> bool:
        return self.writer is not None

    def base_folder(self) -> Path:
        return Path(self.study.recording.folder).expanduser() if self.study.recording.folder.strip() \
            else system.recordings_folder()

    def start(self, participant: str = "", note: str = "") -> Path:
        """Starts a recording and returns its folder."""
        with self._lock:
            if self.writer is not None:
                raise RuntimeError("A recording is already running.")
            if not self.feeds:
                raise RuntimeError("No sensor is connected yet.")
            parent = (self.base_folder() / system.safe_name(self.study.name, "Study")
                      / system.safe_name(participant, "no participant"))
            name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            folder, k = parent / name, 2
            while folder.exists():
                folder, k = parent / f"{name}_{k}", k + 1
            header = {
                "format": "OpenBioRecorder session", "format_version": FORMAT_VERSION, "software": __version__,
                "study": self.study.name, "participant": participant, "note": note,
                "started": "", "stopped": None, "start_host": clock.now(), "stop_host": None,
                "unix_minus_host": clock.unix_minus_host(),
                "computer": system.computer(), "settings": self.study.to_dict(),
            }
            writer = SessionWriter(folder, header)
            for feed in self.feeds.values():
                writer.add_stream(feed.spec)
                feed.missed = 0
                if feed.last_offset:
                    writer.offset(feed.spec.id, *feed.last_offset)
            # a slow disk needs a while for new files, so the recording starts when they are there
            wall, started = datetime.now().astimezone().isoformat(timespec="milliseconds"), clock.now()
            writer.begin(started, started=wall)
            self.started, self.folder, self.writer = started, folder, writer
            self._awake.on()
        for source in list(self.sources.values()):
            source.recording(True)
        self.event(started, "system", "Recording started")
        return folder

    def stop(self) -> Path:
        """Stops the recording, writes everything to disk and returns the folder."""
        with self._lock:
            writer, folder = self.writer, self.folder
            if writer is None or folder is None:
                raise RuntimeError("No recording is running.")
            stopped = clock.now()
            self.event(stopped, "system", "Recording stopped")
            self.folder = None                  # a second call finds no recording to stop
        self._wait_for_late_samples(stopped)
        with self._lock:
            self.writer = None
        for source in list(self.sources.values()):
            source.recording(False)
        writer.close(stopped=datetime.now().astimezone().isoformat(timespec="milliseconds"), stop_host=stopped,
                     unix_minus_host_end=clock.unix_minus_host())
        self._awake.off()
        if writer.error:
            self.note("recording", "problem", writer.error)
        return folder

    def _wait_for_late_samples(self, stopped: float) -> None:
        """Samples that were measured before the stop are still on their way: wait for them, but not for long."""
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            time.sleep(0.05)
            running = [f for f in list(self.feeds.values()) if f.connected and f.spec.rate > 0
                       and stopped - f.last_arrival < 1.5]
            if all(f.ring.count and float(np.nanmax(f.ring.t)) > stopped + 0.05 for f in running):
                return

    def mark(self, label: str, t_host: float | None = None, kind: str = "marker", trial="", task: str = "",
             detail: str = "") -> float:
        """Stores a marker at this moment, or at the given time of ``clock.now()``."""
        t = clock.now() if t_host is None else float(t_host)
        self.event(t, kind, label, trial, task, detail)
        if kind in ("marker", "trial"):
            for source in list(self.sources.values()):
                source.marker(label if not task else f"{label}: {task}", t)
        return t

    def event(self, t_host: float, kind: str, label: str, trial="", task: str = "", detail: str = "") -> None:
        writer = self.writer
        self.recent.append((t_host, kind, label if not task else f"{label}: {task}", writer is not None))
        if writer is not None:
            writer.event(t_host, kind, label, trial, task, detail)
        for call in list(self.listeners):
            try:
                call(t_host, kind, label, task)
            except Exception as problem:
                self.note("events", "problem", str(problem))

    def close(self) -> None:
        if self.recording:
            self.stop()
        self.disconnect()
        markers, self._markers = self._markers, None
        if markers is not None:
            markers.stop()
            markers.join(timeout=3.0)

    # ------------------------------------------------------------------------------------------------- the state
    def free_disk(self) -> float:
        """Free space where the recordings go, in gigabytes."""
        folder = self.base_folder()
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            return shutil.disk_usage(folder).free / 1e9
        except OSError:
            return 0.0

    def status(self) -> dict:
        """Everything the screen shows about sensors and recording."""
        now = clock.now()
        sensors = {}
        for slot in SLOTS:
            source = self.sources.get(slot)
            streams = []
            for feed in [f for f in list(self.feeds.values()) if f.slot == slot]:
                streams.append({
                    "id": feed.spec.id, "modality": feed.spec.modality, "name": feed.spec.name,
                    "channels": feed.spec.channels, "units": feed.spec.units, "rate": feed.spec.rate,
                    "rate_now": round(feed.rate_now(), 1), "count": feed.count, "missed": feed.missed,
                    "age_s": round(now - feed.last_arrival, 2) if feed.count else None,
                    "device": feed.spec.device, "latency_ms": feed.spec.latency_ms,
                    "checks": quality.check(feed) if feed.count else [],
                })
            sensors[slot] = {"state": source.state if source else "off", "message": source.message if source else "",
                             "warning": source.warning if source else "", "sending": self.sending(slot), "streams": streams}
        writer = self.writer
        return {
            "sensors": sensors,
            "marker_programs": self._markers.names if self._markers else [],
            "marks": [{"label": label, "kind": kind, "time_s": t - self.started if recorded else None}
                      for t, kind, label, recorded in list(self.recent)
                      if kind in ("marker", "lsl") and t >= self.started][-40:],
            "recording": writer is not None,
            "seconds": now - self.started if writer else 0.0,
            "folder": str(writer.folder) if writer else "",
            "participant": writer.header["participant"] if writer else "",
            "note": writer.header["note"] if writer else "",
            "megabytes": writer.bytes / 1e6 if writer else 0.0,
            "disk_error": writer.error if writer else "",
            "free_gb": round(self.free_disk(), 1),
            "log": [{"time": wall, "place": place, "state": state, "text": text}
                    for _, wall, place, state, text in list(self.log)[-40:]],
        }
