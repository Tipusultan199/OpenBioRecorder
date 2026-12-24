"""Sensors that send their data through the Lab Streaming Layer (LSL).

LSL is a free standard for sending measurements over a network, and most EEG, EMG and eye tracking programs can use
it. Two of them get special treatment, because their time stamps need it:

* NIC2, the program of the Enobio and Starstim EEG amplifiers. It counts samples on the clock of the amplifier.
* OpenSignals, the program of the biosignalsplux EMG amplifier. It stamps the samples when they arrive and can send a
  sample counter (nSeq) as an extra channel.
"""
from __future__ import annotations

import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque

import numpy as np

from .. import GUIDE, clock
from ..stream import StreamSpec, clean_label
from ..system import install_command
from .base import NotReady, Source, own_labels

UNITS = {"uv": "µV", "µv": "µV", "μv": "µV", "microvolt": "µV", "microvolts": "µV", "mv": "mV", "millivolt": "mV",
         "millivolts": "mV", "v": "V", "volt": "V", "volts": "V"}
COUNTER_NAMES = {"nseq", "seq", "sequence", "samplenumber", "sample_number", "counter"}
GAZE_WORDS = ("gaze", "eye", "pupil")


def library():
    """The pylsl package, or a clear message."""
    try:
        import pylsl
        return pylsl
    except ImportError:
        raise NotReady(f"The package pylsl is missing. Install it with: {install_command('pylsl')}") from None
    except Exception as problem:
        raise NotReady(f"The LSL library could not be loaded ({str(problem).splitlines()[0]}). How to install it: "
                       f"{GUIDE}/troubleshooting.md") from None


def read_description(xml: str) -> dict:
    """Channel names, units and maker from the description that comes with an LSL stream."""
    root = ET.fromstring(xml)
    get = lambda node, name: (node.findtext(name) or "").strip()
    channels = [{c.tag.lower(): (c.text or "").strip() for c in channel}
                for channel in root.iterfind("./desc/channels/channel")]
    maker = " ".join(t for t in [get(root, "name"), get(root, "source_id"), get(root, "type"),
                                 *[(n.text or "").strip() for n in root.iterfind("./desc//manufacturer")],
                                 *[(n.text or "").strip() for n in root.iterfind("./desc//model")]] if t)
    return {
        "name": get(root, "name"), "type": get(root, "type"), "source_id": get(root, "source_id"),
        "host": get(root, "hostname"), "channels": int(get(root, "channel_count") or 0),
        "rate": float(get(root, "nominal_srate") or 0.0), "format": get(root, "channel_format"),
        "labels": [c.get("label") or c.get("name") or c.get("sensor") or "" for c in channels],
        "units": [UNITS.get((c.get("unit") or "").lower(), c.get("unit") or "") for c in channels],
        "maker": maker,
    }


def program_of(d: dict) -> str:
    """NIC2, OpenSignals or nothing, from the description of a stream."""
    if re.search(r"neuroelectrics|enobio|starstim|\bnic2?\b|LSLOutletStreamName", d["maker"], re.I):
        return "NIC2"
    if re.search(r"opensignals|biosignalsplux|\bplux\b", d["maker"], re.I):
        return "OpenSignals"
    return ""


def fits(d: dict, slot: str) -> bool:
    """Does this stream look like the sensor of this place?"""
    kind, name = d["type"].lower(), d["name"].lower()
    if d["format"] == "string" or d["channels"] < 1 or kind in ("markers", "quality"):
        return False
    if slot == "eeg":
        return kind == "eeg"
    if slot == "emg":
        return kind == "emg" or program_of(d) == "OpenSignals"
    return any(w in kind or w in name for w in GAZE_WORDS) and "event" not in name


def find_streams(seconds: float = 1.5) -> list[dict]:
    """All LSL streams on the network."""
    lsl = library()
    found = []
    for info in lsl.resolve_streams(wait_time=seconds):
        d = read_description(info.as_xml())
        d["info"] = info
        found.append(d)
    return sorted(found, key=lambda d: (d["name"], d["type"]))


def host_minus_lsl(lsl) -> float:
    """``clock.now()`` minus the LSL clock of this computer."""
    values = []
    for _ in range(9):
        a = clock.now()
        b = lsl.local_clock()
        values.append((a + clock.now()) / 2.0 - b)
    return float(np.median(values))


def make_spec(d: dict, slot: str, wanted: list[str]) -> tuple[StreamSpec, int | None, str]:
    """The stream description, the place of the sample counter among the channels (or None), and a remark."""
    n = d["channels"]
    labels = (d["labels"] + [""] * n)[:n]
    units = (d["units"] + [""] * n)[:n]
    counter = next((k for k, label in enumerate(labels) if label.lower().replace(" ", "") in COUNTER_NAMES), None)
    if counter is not None and n > 1:
        labels, units = labels[:counter] + labels[counter + 1:], units[:counter] + units[counter + 1:]
    else:
        counter = None
    program = program_of(d)
    if program == "OpenSignals" and len(set(labels)) < len(labels):     # older versions name every channel "RAW"
        labels = [f"{label or 'Ch'} {k + 1}" for k, label in enumerate(labels)]
    labels, remark = own_labels(labels, wanted)
    if program == "NIC2" and slot == "eeg":
        units = [u or "µV" for u in units]
    timing = {"NIC2": "follow", "OpenSignals": "grid"}.get(program, "auto")
    modality = {"eeg": "EEG", "emg": "EMG", "eye": "GAZE"}[slot]
    spec = StreamSpec(id="gaze" if slot == "eye" else slot, modality=modality, name=d["name"], channels=labels,
                      units=units, rate=d["rate"], timing=timing, counter=counter is not None,
                      digits=9 if d["format"] in ("float32", "int8", "int16") else 17,
                      device={"connection": "LSL", "program": program, "type": d["type"], "source_id": d["source_id"]})
    return spec, counter, remark


class LinkClock(threading.Thread):
    """Measures, beside the data, how far the clock of the sending computer is from the clock of this one."""

    def __init__(self, lsl, inlet, use):
        super().__init__(name="lsl-clock", daemon=True)
        self.lsl, self.inlet, self.use = lsl, inlet, use        # use(offset, uncertainty) takes the result
        self.stopping = threading.Event()
        self.start()

    def run(self) -> None:
        shift = host_minus_lsl(self.lsl)
        while not self.stopping.is_set():
            try:
                correction, _, uncertainty = self.inlet.time_correction_ex(timeout=5.0)
            except self.lsl.util.LostError:
                return
            except RuntimeError:                        # no answer: a firewall may block the question
                self.stopping.wait(1.0)
                continue
            if not self.stopping.is_set():
                self.use(correction + shift, uncertainty)
            self.stopping.wait(2.0)


class LslSource(Source):
    """Any LSL stream as EEG, EMG or gaze."""

    def _search(self) -> dict:
        wanted = self.settings.stream.strip().lower()
        found = [d for d in find_streams() if d["format"] != "string"]
        if wanted:
            match = [d for d in found if wanted in (d["name"].lower(), d["source_id"].lower())]
            what = f"the LSL stream {self.settings.stream.strip()!r}"
        else:
            match = [d for d in found if fits(d, self.slot)]
            what = {"eeg": "an EEG stream", "emg": "an EMG stream", "eye": "a gaze stream"}[self.slot] + " on LSL"
        if match:
            return match[0]
        others = ", ".join(sorted({repr(d["name"]) for d in found}))
        raise NotReady(f"Looking for {what}. " + (f"Streams on the network: {others}." if others else
                       "No LSL stream is on the network yet: start the program of the device and turn its LSL output on."))

    def connection(self) -> None:
        lsl = library()
        info = self._search()["info"]
        inlet, link = lsl.StreamInlet(info, max_buflen=60, recover=False), None
        try:
            d = read_description(inlet.info(timeout=5.0).as_xml())      # with the channel names
            spec, counter, remark = make_spec(d, self.slot, self.settings.channels)
            inlet.open_stream(timeout=5.0)
            feed = self.open(spec)
            self.warn(remark)
            link = LinkClock(lsl, inlet, feed.offset)
            seen = clock.now()
            while not self.stopping.is_set():
                values, stamps = inlet.pull_chunk(timeout=0.2, max_samples=2048, min_samples=1, as_numpy=True)
                now = clock.now()
                if len(stamps):
                    seen = now
                    values = np.asarray(values, float)
                    seq = None
                    if counter is not None:
                        seq = values[:, counter]
                        values = np.delete(values, counter, axis=1)
                    feed.push(stamps, values, seq, now)
                    self.say("on", f"Receiving {spec.name}")
                    time.sleep(0.002)                                   # let a few samples gather
                elif now - seen > 3.0:
                    self.say("problem", f"{spec.name} is connected but sends no data. Is the measurement running?")
        except lsl.util.LostError:
            self.say("problem", "The LSL stream has stopped. Waiting for it to come back.")
        except lsl.util.TimeoutError:
            raise NotReady(f"The stream {info.name()!r} was found but does not answer. A firewall may block it: allow "
                           "Python in the firewall for private networks.") from None
        finally:
            if link:
                link.stopping.set()
            inlet.close_stream()


class MarkerProgram:
    """One program that sends markers over LSL."""

    def __init__(self, lsl, info):
        self.name = clean_label(info.name())
        self.key = (info.name(), info.source_id() or info.uid())    # stays the same when the program is started again
        self.inlet = lsl.StreamInlet(info)                          # comes back by itself after a break in the network
        self.inlet.open_stream(timeout=2.0)
        self.offset, self.since = None, clock.now()
        self.clock = LinkClock(lsl, self.inlet, self._measured)

    def _measured(self, offset: float, _) -> None:
        self.offset = offset

    def read(self) -> list[tuple[str, float, float]]:
        """New markers: label, time, and the time stamp as it was sent."""
        if self.offset is None and clock.now() - self.since < 10.0:
            return []                                   # the markers wait until the clock of their program is known
        samples, stamps = self.inlet.pull_chunk(timeout=0.0)
        now, out = clock.now(), []
        for sample, stamp in zip(samples, stamps):
            t = stamp + (self.offset or 0.0)
            if self.offset is None or not -0.05 <= now - t <= 60.0:         # a time stamp that cannot be true
                t = now
            out.append((" ".join(str(v) for v in sample).strip(), t, stamp))
        return out

    def close(self) -> None:
        self.clock.stopping.set()
        self.inlet.close_stream()


class MarkerListener(threading.Thread):
    """Receives the markers of other programs: every LSL stream of type Markers on the network.

    It listens from the moment the sensors are connected, not only from the start of a recording, so that the first
    markers of an experiment are not missed.
    """

    def __init__(self, rig):
        super().__init__(name="lsl-markers", daemon=True)
        self.rig = rig
        self.stopping = threading.Event()
        self.names: list[str] = []                      # marker streams on the network now
        self.programs: dict[str, MarkerProgram] = {}
        self._again: dict[str, float] = {}              # when to try a stream again that could not be opened
        self._seen: deque = deque(maxlen=500)

    def stop(self) -> None:
        self.stopping.set()

    def run(self) -> None:
        try:
            lsl = library()
        except NotReady:
            return
        resolver = lsl.ContinuousResolver("type", "Markers")
        looked = -np.inf
        while not self.stopping.wait(0.02):
            if clock.now() - looked > 0.5:
                looked = clock.now()
                self._look(lsl, {info.uid(): info for info in resolver.results()})
            for uid in list(self.programs):
                self._read(uid)
        for program in self.programs.values():
            program.close()

    def _look(self, lsl, visible: dict) -> None:
        """Connects to new programs, and leaves those that were started again."""
        self.names = sorted({clean_label(info.name()) for info in visible.values()})
        for uid, info in visible.items():
            if uid in self.programs or clock.now() < self._again.get(uid, 0.0):
                continue
            try:
                self.programs[uid] = MarkerProgram(lsl, info)
                self.rig.note("markers", "on", f"Receiving the LSL markers of {info.name()}")
            except RuntimeError as problem:
                self._again[uid] = clock.now() + 10.0
                self.rig.note("markers", "problem", f"The LSL markers of {info.name()} do not arrive: {problem}")
        now = {program.key for uid, program in self.programs.items() if uid in visible}
        for uid in [u for u, program in self.programs.items() if u not in visible and program.key in now]:
            self._read(uid)
            if uid in self.programs:
                self.programs.pop(uid).close()

    def _read(self, uid: str) -> None:
        program = self.programs[uid]
        try:
            markers = program.read()
        except RuntimeError:                            # the program has ended
            self.programs.pop(uid).close()
            return
        for label, t, stamp in markers:
            this = (program.key, label, stamp)          # a program that was started again can be connected twice
            if label and this not in self._seen:
                self._seen.append(this)
                self.rig.mark(label, t, kind="lsl", detail=program.name)
