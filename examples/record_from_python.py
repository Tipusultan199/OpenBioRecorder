"""Records from your own Python program, without the browser. This example uses simulated sensors.

Load your own study file instead:  study = Study.load("my_study.toml")
"""
import time

import openbiorecorder
from openbiorecorder import Rig, Study

study = Study.from_dict({
    "name": "From Python",
    "eeg": {"use": True, "device": "simulated"},
    "emg": {"use": True, "device": "simulated"},
})

with Rig(study) as rig:
    if not rig.wait_ready(30):
        raise SystemExit("A sensor is missing.")
    rig.start("P01")
    for k in range(3):
        rig.mark(f"event {k + 1}")
        time.sleep(1.0)
    folder = rig.stop()

session = openbiorecorder.load(folder)
print(folder)
print(session["emg"].head())
