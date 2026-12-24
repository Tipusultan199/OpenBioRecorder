"""The settings of a study: which sensors, which trials, which markers.

They live in one TOML file that can be edited by hand, shared with a colleague or kept with the data. The app writes
the same file. A copy of the settings is stored in every recording.
"""
from __future__ import annotations

import difflib
import os
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:                 # Python 3.10
    import tomli as tomllib

SLOTS = ("eeg", "emg", "eye")
SLOT_NAMES = {"eeg": "EEG", "emg": "EMG", "eye": "Eye tracking"}
DEVICES = {                                 # what can be connected in each place
    "eeg": ("lsl", "brainflow", "simulated"),
    "emg": ("lsl", "plux", "brainflow", "simulated"),
    "eye": ("neon", "lsl", "simulated"),
}
TIMINGS = ("auto", "stamps", "follow", "grid")
CONVERSIONS = ("auto", "none", "plux-emg")
ORDERS = ("random", "blocks", "listed")
STARTS = ("automatic", "manual")
EXPORTS = ("csv", "merged", "trials", "imotions", "xdf", "mat")


class StudyError(ValueError):
    """A setting that cannot be used, explained in one sentence."""


@dataclass
class Sensor:
    """One of the three sensors."""
    use: bool = False
    device: str = "lsl"
    stream: str = ""            # LSL: name of the stream; empty: the first one that fits
    address: str = ""           # Neon: IP address; biosignalsplux: Bluetooth address; BrainFlow: port or IP address
    board: str = ""             # BrainFlow: name of the board, for example CYTON_BOARD
    rate: float = 0.0           # samples per second, where the device leaves the choice; 0: the usual rate
    channels: list[str] = field(default_factory=list)       # your own channel names, for example Fz, C3, Cz
    convert: str = "auto"       # EMG: "plux-emg" turns raw 16-bit counts into millivolts
    timing: str = "auto"        # how time stamps are treated, see docs/timing.md
    latency_ms: float = 0.0     # constant delay of the device, measured with the sync test
    record_on_phone: bool = False       # Neon: also record on the phone, with the scene video, and send the markers there


@dataclass
class Trials:
    """The trial runner: a list of tasks that is shown to the participant."""
    use: bool = False
    tasks: list[str] = field(default_factory=lambda: ["Task A", "Task B"])
    repeats: int = 10
    order: str = "random"       # random: every task once per round, shuffled; blocks: A A A B B B; listed: A B A B
    first_rest_s: float = 5.0
    rest_s: float = 3.0
    rest_extra_s: float = 1.0   # a random extra rest up to this long, so that nobody can guess the cue
    cue_s: float = 4.0
    break_every: int = 0        # pause after this many trials; 0: no breaks
    start: str = "automatic"    # manual: you start every trial with the space bar
    sound: bool = True          # a beep with every cue
    instructions: str = "Please wait for the task to appear, then start right away."


@dataclass
class Recording:
    """Where and how sessions are stored."""
    folder: str = ""            # empty: the folder OpenBioRecordings in your home folder
    exports: list[str] = field(default_factory=lambda: ["csv"])     # made automatically after every recording
    lsl_markers: bool = True    # record every LSL marker stream on the network (PsychoPy, Presentation, ...)


@dataclass
class Study:
    """All settings of a study."""
    name: str = "My study"
    eeg: Sensor = field(default_factory=Sensor)
    emg: Sensor = field(default_factory=Sensor)
    eye: Sensor = field(default_factory=lambda: Sensor(device="neon"))
    trials: Trials = field(default_factory=Trials)
    recording: Recording = field(default_factory=Recording)
    markers: list[str] = field(default_factory=lambda: ["Marker 1", "Marker 2", "Marker 3"])    # buttons, keys 1 to 9

    def sensor(self, slot: str) -> Sensor:
        return getattr(self, slot)

    @property
    def used(self) -> list[str]:
        return [slot for slot in SLOTS if self.sensor(slot).use]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Study":
        study = _fill(cls(), data, "")
        study.check()
        return study

    @classmethod
    def load(cls, path) -> "Study":
        path = Path(path)
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise StudyError(f"There is no file {path}.") from None
        except tomllib.TOMLDecodeError as problem:
            raise StudyError(f"{path.name} is not a valid TOML file: {problem}") from None
        return cls.from_dict(data)

    def save(self, path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_text(to_toml(self.to_dict()), encoding="utf-8")
        os.replace(part, path)

    def check(self) -> None:
        """Raises StudyError when a value cannot be used."""
        if not self.name.strip():
            raise StudyError("The study needs a name.")
        for slot in SLOTS:
            sensor, where = self.sensor(slot), SLOT_NAMES[slot]
            _one_of(sensor.device, DEVICES[slot], f"{where}: device")
            _one_of(sensor.timing, TIMINGS, f"{where}: timing")
            _one_of(sensor.convert, CONVERSIONS, f"{where}: convert")
            _between(sensor.rate, 0, 100000, f"{where}: rate")
            _between(sensor.latency_ms, -10000, 10000, f"{where}: latency_ms")
        t = self.trials
        _one_of(t.order, ORDERS, "Trials: order")
        _one_of(t.start, STARTS, "Trials: start")
        _between(t.repeats, 1, 10000, "Trials: repeats")
        _between(t.first_rest_s, 0, 3600, "Trials: first_rest_s")
        _between(t.rest_s, 0, 3600, "Trials: rest_s")
        _between(t.rest_extra_s, 0, 3600, "Trials: rest_extra_s")
        _between(t.cue_s, 0.1, 3600, "Trials: cue_s")
        _between(t.break_every, 0, 100000, "Trials: break_every")
        if t.use and not [task for task in t.tasks if task.strip()]:
            raise StudyError("Trials: name at least one task.")
        for export in self.recording.exports:
            _one_of(export, EXPORTS, "Recording: exports")
        if len(self.markers) > 9:
            raise StudyError("There can be at most 9 marker buttons, for the keys 1 to 9.")


def _one_of(value, allowed, where: str) -> None:
    if value not in allowed:
        raise StudyError(f"{where} must be one of {', '.join(allowed)}, not {value!r}.")


def _between(value, low, high, where: str) -> None:
    if not low <= value <= high:                    # also refuses "not a number"
        raise StudyError(f"{where} must be between {low} and {high}, not {value}.")


def _fill(target, data: dict, where: str):
    """Copies a dictionary into a settings object and checks names and types on the way."""
    if not isinstance(data, dict):
        raise StudyError(f"{where.rstrip('.') or 'The study'} must be a table of settings.")
    known = {f.name for f in fields(target)}
    for key, value in data.items():
        if key not in known:
            close = difflib.get_close_matches(key, known, 1)
            hint = f" Did you mean {close[0]!r}?" if close else f" Known settings: {', '.join(sorted(known))}."
            raise StudyError(f"There is no setting {where + key!r}.{hint}")
        now = getattr(target, key)
        if is_dataclass(now):
            _fill(now, value, f"{where}{key}.")
            continue
        try:
            if isinstance(now, bool):
                if not isinstance(value, bool):
                    raise TypeError
            elif isinstance(now, int):
                if isinstance(value, bool) or int(value) != float(value):
                    raise TypeError
                value = int(value)
            elif isinstance(now, float):
                if isinstance(value, bool):
                    raise TypeError
                value = float(value)
            elif isinstance(now, list):
                if not isinstance(value, (list, tuple)) or not all(isinstance(v, (str, int, float)) for v in value):
                    raise TypeError
                value = [str(v) for v in value]
            elif not isinstance(value, str):
                raise TypeError
        except (TypeError, ValueError):
            kind = {bool: "true or false", int: "a whole number", float: "a number", list: "a list"}.get(type(now), "text")
            raise StudyError(f"{where + key} must be {kind}, not {value!r}.") from None
        setattr(target, key, value)
    return target


# ------------------------------------------------------------------------------------------------------ writing TOML
def _toml_text(text: str) -> str:
    out = ['"']
    for c in text:
        if c in '"\\':
            out.append("\\" + c)
        elif c == "\n":
            out.append("\\n")
        elif c == "\t":
            out.append("\\t")
        elif ord(c) < 32 or ord(c) == 127:
            out.append(f"\\u{ord(c):04x}")
        else:
            out.append(c)
    return "".join(out) + '"'


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return _toml_text(str(value))


def to_toml(data: dict) -> str:
    """A dictionary with one level of tables as TOML text."""
    simple = [f"{k} = {_toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    tables = [f"\n[{k}]\n" + "\n".join(f"{a} = {_toml_value(b)}" for a, b in v.items())
              for k, v in data.items() if isinstance(v, dict)]
    return "\n".join(simple + tables) + "\n"
