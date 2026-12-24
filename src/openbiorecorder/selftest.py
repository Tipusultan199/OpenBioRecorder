"""A quick check of the installation: ``openbiorecorder selftest``.

It records three simulated sensors with trials into a temporary folder, opens the recording, makes every export, and
compares the result with what was simulated.
"""
from __future__ import annotations

import importlib.util
import tempfile
import time

import numpy as np

from . import __version__, system
from .export import EXPORTS, export
from .report import remarks, write_report
from .rig import Rig
from .session import load
from .study import SLOTS, Study
from .trials import TrialRunner

OPTIONAL = (("pylsl", "EEG and EMG programs over LSL"), ("pupil_labs", "Pupil Labs Neon"),
            ("brainflow", "OpenBCI and other boards"), ("scipy", "MATLAB files"))


def _study(folder: str) -> Study:
    study = Study(name="Self-test")
    for slot in SLOTS:
        study.sensor(slot).use, study.sensor(slot).device = True, "simulated"
    study.recording.folder, study.recording.lsl_markers = folder, False
    study.trials.tasks, study.trials.repeats = ["Left", "Right"], 2
    study.trials.first_rest_s = study.trials.rest_s = study.trials.rest_extra_s = 0.2
    study.trials.cue_s = 0.8
    return study


def run() -> int:
    """Prints one line per check. Returns 0 when everything works."""
    failed = 0

    def check(good, text: str) -> None:
        nonlocal failed
        failed += not good
        print(f"  {'pass' if good else 'FAIL'}  {text}", flush=True)

    print(f"OpenBioRecorder {__version__}, {system.computer()['system']}, Python {system.computer()['python']}")
    print("Recording three simulated sensors for a few seconds ...", flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        with Rig(_study(folder)) as rig:
            check(rig.wait_ready(20), "all sensors send data")
            rig.start("Test")
            runner = TrialRunner(rig, rig.study.trials)
            runner.start()
            marked = rig.mark("hello")
            end = time.monotonic() + 30
            while runner.running and time.monotonic() < end:
                time.sleep(0.05)
            session = load(rig.stop())
        for name, rate in (("eeg", 500.0), ("emg", 1000.0), ("gaze", 200.0), ("imu", 104.0)):
            s = session.stream(name)
            steady = abs(s.timing.rate / rate - 1.0) < 0.02 and np.all(np.diff(s.times) >= 0)
            check(steady and len(s.times) > 0.85 * rate * session.duration,
                  f"{name}: {len(s.times)} samples, {s.timing.rate:.1f} per second")
        for name in ("eeg", "emg"):
            check(session.stream(name).timing.lost == 0, f"{name}: no sample was lost")
        event = session.events[session.events["label"] == "hello"]
        check(len(event) == 1 and abs(float(event["t_host"].iloc[0]) - marked) < 1e-5, "the marker has its exact time")
        check(len(session.trials) == 4 and session.trials["ok"].all(), "4 trials are complete")
        for kind in EXPORTS:
            if kind == "mat" and importlib.util.find_spec("scipy") is None:
                continue
            files = export(session, kind)
            check(files and all(f.stat().st_size for f in files), f"export {kind}: {len(files)} files")
        check(write_report(session).stat().st_size > 10000, "the report was written")
        check(not any(r["level"] == "problem" for r in remarks(session)), "the report shows no problem")
    print("Optional parts:")
    for package, purpose in OPTIONAL:
        print(f"  {'installed     ' if importlib.util.find_spec(package) else 'not installed '} {package}: {purpose}")
    print("Everything works." if not failed else f"{failed} checks failed.")
    return 1 if failed else 0
