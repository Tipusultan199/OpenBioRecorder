"""Writes a session to disk.

Every stream goes to its own CSV file, with the raw time stamps and the arrival times. One thread does all the
writing, so a slow disk never holds up a sensor. The files are written every half second and forced to the disk
every five seconds: after a crash or a power cut, everything up to the last seconds is there and can be opened.
"""
from __future__ import annotations

import csv
import io
import json
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np

from .stream import StreamSpec

WRITE_EVERY_S = 0.5
SYNC_EVERY_S = 5.0
EVENT_COLUMNS = ["t_host", "time_s", "kind", "label", "trial", "task", "detail"]
CLOCK_COLUMNS = ["stream", "t_host", "offset_s", "uncertainty_s"]


def write_json(path: Path, data: dict) -> None:
    """Writes a JSON file in one step: a crash leaves the old or the new file, never half a file."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    part = path.with_suffix(".part")
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(20):
        try:
            os.replace(part, path)
            return
        except PermissionError:                     # Windows: a virus scanner or a viewer has the file open
            if attempt == 19:
                raise
            time.sleep(0.05)


def csv_line(values) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerow(values)
    return out.getvalue()


class _File:
    """A text file that only grows. A failed write (disk full) is repeated later without damage to the file."""

    def __init__(self, path: Path, header: str):
        self.handle = open(path, "xb", buffering=0)
        self.waiting = [header.encode("utf-8")]
        self.size = 0

    def add(self, text: str) -> None:
        self.waiting.append(text.encode("utf-8"))

    def write(self) -> None:
        if not self.waiting:
            return
        data = b"".join(self.waiting)
        self.waiting = [data]
        try:
            done = 0
            while done < len(data):
                done += self.handle.write(data[done:])
        except OSError:
            self.handle.truncate(self.size)
            self.handle.seek(self.size)
            raise
        self.size += len(data)
        self.waiting = []

    def sync(self) -> None:
        os.fsync(self.handle.fileno())


class SessionWriter:
    """The files of one recording. They are made first; ``begin`` sets the moment at which the recording starts."""

    def __init__(self, folder: Path, header: dict, start_host: float = 0.0):
        self.folder = Path(folder)
        (self.folder / "streams").mkdir(parents=True)
        self.start_host = start_host
        self.header = dict(header)
        self.header["streams"] = []
        self.rows: dict[str, int] = {}
        self._disk_error = ""
        self._bad_data = ""
        self._formats: dict[str, str] = {}
        self._files: dict[str, _File] = {}
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._files["events"] = _File(self.folder / "events.csv", csv_line(EVENT_COLUMNS))
        self._files["clock"] = _File(self.folder / "clock.csv", csv_line(CLOCK_COLUMNS))
        write_json(self.folder / "session.json", self.header)
        self._thread = threading.Thread(target=self._run, name="session-writer", daemon=True)
        self._thread.start()

    def begin(self, start_host: float, **changes) -> None:
        self.start_host = start_host
        self.change_header(start_host=start_host, **changes)

    # called by the sensors and the program, from any thread
    def add_stream(self, spec: StreamSpec) -> None:
        self._queue.put(("stream", spec))

    def data(self, stream: str, t_device, t_arrival, values, seq=None) -> None:
        self._queue.put(("data", stream, t_device, t_arrival, values, seq))

    def event(self, t_host: float, kind: str, label: str, trial="", task: str = "", detail: str = "") -> None:
        row = [f"{t_host:.6f}", f"{t_host - self.start_host:.6f}", kind, label, trial, task, detail]
        self._queue.put(("text", "events", csv_line(row)))

    def offset(self, stream: str, t_host: float, offset_s: float, uncertainty_s: float) -> None:
        self._queue.put(("text", "clock", csv_line([stream, f"{t_host:.6f}", f"{offset_s:.9f}", f"{uncertainty_s:.6f}"])))

    def change_header(self, **changes) -> None:
        self._queue.put(("header", changes))

    @property
    def error(self) -> str:
        return self._disk_error or self._bad_data

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self._files.values())

    @property
    def backlog(self) -> int:
        return self._queue.qsize()

    def close(self, **changes) -> None:
        """Writes everything that is waiting and closes the files."""
        self._queue.put(("close", changes))
        self._thread.join(timeout=60)

    # the writing thread
    def _run(self) -> None:
        wrote = synced = time.monotonic()
        closing = None
        while closing is None:
            try:
                item = self._queue.get(timeout=max(0.01, wrote + WRITE_EVERY_S - time.monotonic()))
                if item[0] == "close":
                    closing = item[1]
                else:
                    self._take(item)
            except queue.Empty:
                pass
            except Exception as problem:            # one bad chunk must not end the recording
                self._bad_data = f"A part of the data could not be written: {problem}"
            now = time.monotonic()
            if now - wrote >= WRITE_EVERY_S:
                self._write(sync=now - synced >= SYNC_EVERY_S)
                wrote = now
                if now - synced >= SYNC_EVERY_S:
                    synced = now
        for stream in self.header["streams"]:
            stream["rows"] = self.rows.get(stream["id"], 0)
        self.header.update(closing)
        for _ in range(20):                         # a full disk: give the user some time to free space
            if self._write(sync=True):
                break
            time.sleep(0.5)
        try:
            write_json(self.folder / "session.json", self.header)
        except OSError as problem:
            self._disk_error = _disk_message(problem)
        for f in self._files.values():
            f.handle.close()

    def _take(self, item) -> None:
        kind = item[0]
        if kind == "data":
            _, stream, t_device, t_arrival, values, seq = item
            columns = [t_device, t_arrival] + ([seq] if seq is not None else [])
            table = np.column_stack([*columns, values])
            self._files[stream].add((self._formats[stream] * len(table)) % tuple(table.ravel().tolist()))
            self.rows[stream] += len(table)
        elif kind == "text":
            self._files[item[1]].add(item[2])
        elif kind == "stream":
            spec: StreamSpec = item[1]
            if spec.id in self._files:
                return
            names = ["t_device", "t_arrival"] + (["counter"] if spec.counter else []) + spec.channels
            self._files[spec.id] = _File(self.folder / "streams" / f"{spec.id}.csv", csv_line(names))
            self._formats[spec.id] = ",".join(["%.6f", "%.6f"] + (["%d"] if spec.counter else [])
                                              + ["%.6f" if c in ("start_s", "end_s") else f"%.{spec.digits}g"
                                                 for c in spec.channels]) + "\n"
            self.rows[spec.id] = 0
            self.header["streams"].append({**spec.to_dict(), "file": f"streams/{spec.id}.csv"})
            write_json(self.folder / "session.json", self.header)
        elif kind == "header":
            self.header.update(item[1])
            write_json(self.folder / "session.json", self.header)

    def _write(self, sync: bool) -> bool:
        try:
            for f in list(self._files.values()):
                f.write()
                if sync:
                    f.sync()
            self._disk_error = ""
            return True
        except OSError as problem:
            self._disk_error = _disk_message(problem)
            return False


def _disk_message(problem: OSError) -> str:
    return (f"The disk does not take the data ({problem.strerror or problem}). Free some space or reconnect the drive; "
            "the recording stays in memory until then.")
