"""Recordings made from arrays, so that tests do not need to wait for a real one."""
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from openbiorecorder.recorder import SessionWriter
from openbiorecorder.session import Session, load
from openbiorecorder.stream import StreamSpec

START = 1000.0              # clock.now() at the start of every recording that is made here


def until(test, seconds: float = 12.0) -> bool:
    """Waits until ``test()`` is true."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.02)
    return False


def spec(name: str, modality: str, channels, rate: float, **more) -> StreamSpec:
    return StreamSpec(name, modality, f"Test {name}", list(channels), rate=rate, **{"timing": "stamps", **more})


def build(folder, streams, events=(), seconds: float = 10.0, closed: bool = True, **header) -> Session:
    """A recording on disk. ``streams``: (spec, times, values[, counter]); times count from the start."""
    info = {"format": "OpenBioRecorder session", "format_version": 1, "software": "test", "study": "Test study",
            "participant": "P1", "note": "", "started": "2026-01-02T03:04:05.000+00:00", "stopped": None,
            "start_host": START, "stop_host": None, "unix_minus_host": 1.7e9, "settings": {}}
    writer = SessionWriter(Path(folder), {**info, **header}, START)
    for one, t, values, *counter in streams:
        writer.add_stream(one)
        t, values = START + np.asarray(t, float), np.asarray(values, float).reshape(len(t), len(one.channels))
        for part in np.array_split(np.arange(len(t)), max(1, len(t) // 200)):
            if len(part):
                writer.data(one.id, t[part], t[part] + 0.005, values[part], counter[0][part] if counter else None)
    for t, kind, label, *more in events:
        writer.event(START + t, kind, label, *more)
    writer.close(**({"stop_host": START + seconds, "stopped": "2026-01-02T03:05:05.000+00:00"} if closed else {}))
    if writer.error:
        raise RuntimeError(writer.error)
    return load(folder)


class FolderTest(unittest.TestCase):
    """A test with a folder of its own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


def three_sensors(folder, seconds: float = 10.0, gap=(4.0, 4.5), **header) -> Session:
    """EEG, EMG, gaze, head motion and eye events with values that are functions of the time; the EEG has a gap."""
    t = np.arange(0, seconds, 1 / 500)
    eeg = t[(t < gap[0]) | (t >= gap[1])]
    emg, gaze, imu = np.arange(0, seconds, 1 / 1000), np.arange(0, seconds, 1 / 200), np.arange(0, seconds, 1 / 100)
    trials = []
    for k, (task, at) in enumerate([("Reach", 1.0), ("Grasp", 3.0), ("Reach", 5.0), ("Grasp", 7.0)], 1):
        trials += [(at, "trial", "cue", k, task), (at + 0.01, "trial", "cue_shown", k, task, "10 ms"),
                   (at + 1.5, "trial", "trial_end", k, task)]
    return build(folder, [
        (spec("eeg", "EEG", ["Fz", "Cz"], 500, units=["µV", "µV"]), eeg, np.column_stack([eeg * 10, -eeg])),
        (spec("emg", "EMG", ["Flexor"], 1000, units=["mV"]), emg, emg * 2),
        (spec("gaze", "GAZE", ["x", "y", "worn", "pupil_diameter_left"], 200), gaze,
         np.column_stack([gaze * 100, gaze * 50, gaze * 0 + 1, gaze * 0 + 3])),
        (spec("imu", "IMU", ["gyro_x", "acc_x", "quaternion_w", "quaternion_x", "quaternion_y", "quaternion_z"], 100), imu,
         np.column_stack([imu, imu * 0 + 1, imu * 0 + 1, imu * 0, imu * 0, imu * 0])),
        (spec("eye_events", "EYE_EVENTS", ["event", "start_s", "end_s"], 0), [2.2, 6.0],
         [[4, START + 2.0, START + 2.2], [1, START + 5.0, START + 6.0]]),
    ], [(0.0, "system", "Recording started"), *trials, (5.2, "trial", "bad", 3, "Reach", "to be repeated"),
        (2.5, "marker", "hello, world"), (8.0, "lsl", "from outside", "", "", "Other program"),
        (seconds, "system", "Recording stopped")], seconds, **header)
