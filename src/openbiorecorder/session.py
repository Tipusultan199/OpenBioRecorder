"""Opens a recording and puts all streams on one time axis.

    session = load("OpenBioRecordings/My study/P01/2026-12-23_10-15-00")
    session.streams                 # what was recorded
    session["emg"]                  # table with time_s and one column per channel, in physical units
    session.stream("emg").timing    # what the timing code found: rate, jitter, lost samples, gaps
    session.events, session.trials

``time_s`` counts seconds from the start of the recording and is the same clock for every stream.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import clock, units
from .stream import MODALITIES, StreamSpec


class SessionError(Exception):
    """A folder that cannot be opened as a recording, explained in one sentence."""


def _read_table(path: Path, **options) -> pd.DataFrame:
    """A table that may end in the middle of a line, because the computer or the program stopped."""
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    with open(path, "rb") as f:
        f.seek(-1, 2)
        whole = f.read(1) == b"\n"
    table = pd.read_csv(path, on_bad_lines="skip", **options)
    return table if whole else table.iloc[:-1]


class Stream:
    """One stream of a recording. The data are read from disk when they are first used."""

    def __init__(self, session: "Session", spec: StreamSpec, path: Path):
        self.session, self.spec, self.path = session, spec, path
        self._raw = self._done = None

    def __repr__(self) -> str:
        return f"<{self.spec.modality} {self.spec.id}: {len(self.spec.channels)} channels, {self.spec.rate:g} Hz>"

    @property
    def raw(self) -> pd.DataFrame:
        """The file as it was recorded: t_device, t_arrival, counter (if the device has one) and the channels."""
        if self._raw is None:
            exact = {"float_precision": "round_trip"} if self.spec.digits > 9 else {}       # slower, for 64-bit numbers
            table = _read_table(self.path, **exact)
            names = ["t_device", "t_arrival"] + (["counter"] if self.spec.counter else []) + self.spec.channels
            if table.empty:
                table = pd.DataFrame(columns=names, dtype=float)
            table.columns = names
            self._raw = table.apply(pd.to_numeric, errors="coerce").dropna(subset=["t_device", "t_arrival"])
        return self._raw

    def _make(self):
        if self._done is None:
            raw, s = self.raw, self.session
            offsets = s.offsets[s.offsets["stream"] == self.spec.id] if len(s.offsets) else None
            measured = None if offsets is None or offsets.empty else (offsets["t_host"].to_numpy(float),
                                                                      offsets["offset_s"].to_numpy(float))
            t, timing = clock.align(
                raw["t_device"].to_numpy(float), raw["t_arrival"].to_numpy(float), self.spec.rate, measured,
                timing=self.spec.timing, seq=raw["counter"].to_numpy(float) if self.spec.counter else None,
                latency_ms=self.spec.latency_ms, least_delay_ms=self.spec.least_delay_ms)
            t = t - s.start_host
            values = raw[self.spec.channels].to_numpy(float, copy=True)
            values, unit, remark = units.convert(self.spec, values, s.conversion(self.spec))
            if self.spec.modality == "EYE_EVENTS":                  # start and end of a blink are times as well
                lines = clock.fit_offsets(*measured) if measured else []
                for k, name in enumerate(self.spec.channels):
                    if name in ("start_s", "end_s"):
                        values[:, k] = clock.to_host(values[:, k], raw["t_arrival"], lines) - s.start_host
            inside = (t >= 0.0) & (t <= s.duration + 1e-9)          # between the start and the stop button
            timing.gaps = [clock.Gap(g.start - s.start_host - self.spec.latency_ms / 1000.0, g.seconds, g.samples)
                           for g in timing.gaps]
            outside = [g for g in timing.gaps if g.start + g.seconds <= 0 or g.start >= s.duration]
            timing.gaps = [g for g in timing.gaps if g not in outside]
            timing.lost -= sum(g.samples for g in outside)
            self._done = t[inside], values[inside], unit, remark, timing, inside
        return self._done

    @property
    def times(self) -> np.ndarray:
        """Seconds since the start of the recording, one per sample."""
        return self._make()[0]

    @property
    def values(self) -> np.ndarray:
        """Samples x channels, in physical units."""
        return self._make()[1]

    @property
    def units(self) -> list[str]:
        return self._make()[2]

    @property
    def conversion(self) -> str:
        """What was done to the numbers of the device; empty when nothing was."""
        return self._make()[3]

    @property
    def timing(self) -> clock.Timing:
        return self._make()[4]

    @property
    def rows(self) -> pd.DataFrame:
        """The recorded lines (see ``raw``) that belong to ``times``."""
        return self.raw[self._make()[5]]

    def table(self) -> pd.DataFrame:
        """time_s and one column per channel."""
        return pd.DataFrame({"time_s": self.times, **{c: self.values[:, k] for k, c in enumerate(self.spec.channels)}})

    def window(self, start_s: float, stop_s: float) -> pd.DataFrame:
        """The samples between two moments."""
        a, b = np.searchsorted(self.times, [start_s, stop_s])
        return self.table().iloc[a:b].reset_index(drop=True)


class Session:
    """A recording on disk."""

    def __init__(self, folder):
        self.folder = Path(folder)
        path = self.folder / "session.json"
        try:
            self.info = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SessionError(f"{self.folder} is not a recording: it has no session.json.") from None
        except ValueError as problem:
            raise SessionError(f"{path} is damaged: {problem}") from None
        if not str(self.info.get("format", "")).startswith("OpenBioRecorder"):
            raise SessionError(f"{path} does not belong to a OpenBioRecorder recording.")
        self.start_host = float(self.info["start_host"])
        self.offsets = _read_table(self.folder / "clock.csv")
        self.events = _read_table(self.folder / "events.csv", keep_default_na=False)
        if len(self.events):                                    # the file has them in the order in which they came in
            self.events = self.events.sort_values("time_s", kind="stable", ignore_index=True)
        self.streams: dict[str, Stream] = {}
        order = {name: k for k, name in enumerate(MODALITIES)}
        for entry in sorted(self.info.get("streams", []), key=lambda e: order.get(e.get("modality"), len(order))):
            spec = StreamSpec.from_dict(entry)
            self.streams[spec.id] = Stream(self, spec, self.folder / entry["file"])
        self._duration = None

    def __repr__(self) -> str:
        return f"<Session {self.name}: {', '.join(self.streams)}; {self.duration:.1f} s>"

    def __getitem__(self, stream: str) -> pd.DataFrame:
        return self.stream(stream).table()

    def stream(self, name: str) -> Stream:
        if name not in self.streams:
            raise KeyError(f"This recording has no stream {name!r}. It has: {', '.join(self.streams) or 'none'}.")
        return self.streams[name]

    @property
    def name(self) -> str:
        return f"{self.info.get('participant') or 'no participant'} {self.folder.name}"

    @property
    def finished(self) -> bool:
        """False when the program or the computer stopped before the recording was closed."""
        return self.info.get("stop_host") is not None

    @property
    def duration(self) -> float:
        """Seconds from start to stop."""
        if self._duration is None:
            if self.finished:
                self._duration = float(self.info["stop_host"]) - self.start_host
            else:
                last = [float(s.raw["t_arrival"].iloc[-1]) for s in self.streams.values() if len(s.raw)]
                self._duration = max(last, default=self.start_host) - self.start_host
        return self._duration

    @property
    def trials(self) -> pd.DataFrame:
        """One row per trial of the trial runner; empty without trials."""
        from .trials import trials_table
        return trials_table(self.events)

    def conversion(self, spec: StreamSpec) -> str:
        return self.info.get("settings", {}).get("emg", {}).get("convert", "auto") if spec.modality == "EMG" else "none"

    def unix(self, time_s):
        """Wall-clock time (Unix seconds) of a moment in the recording."""
        return np.asarray(time_s, float) + self.start_host + float(self.info["unix_minus_host"])


def load(folder) -> Session:
    """Opens a recording folder (or its session.json)."""
    folder = Path(folder).expanduser()
    return Session(folder.parent if folder.name == "session.json" else folder)


def find_sessions(base) -> list[Path]:
    """All recording folders below a folder, newest first."""
    base = Path(base)
    if not base.exists():
        return []
    found = [p.parent for depth in ("session.json", "*/session.json", "*/*/session.json", "*/*/*/session.json")
             for p in base.glob(depth)]
    return sorted(set(found), key=lambda p: p.name, reverse=True)
