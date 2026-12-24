"""Sends LSL streams with known sample times, for test_lsl.py. It runs as a program of its own, like a real device.

    python tests/lsl_sender.py eeg emg gaze markers

The first line of the output is the moment of the first sample on the clock of this computer. It ends with its input.
With ``last`` it sends one more marker right before it ends.
"""
import json
import sys
import threading
import time

import numpy as np
import pylsl

SCALE = 10.0                                    # value of the first EEG and gaze channel = true time since the begin x 10
RATES = {"eeg": 500.0 * (1 - 46e-6), "emg": 1000.0 * (1 + 90e-6), "gaze": 200.0}        # true samples per second
DELAY = {"eeg": 0.008, "emg": 0.012, "gaze": 0.004}
LOST = {*range(1200, 1230), 2500}               # sample numbers of the EMG that never arrive
FIRST = 65000                                   # the sample counter starts here


def outlet(name, kind, labels, units, rate, maker="", form="float32"):
    info = pylsl.StreamInfo(name, kind, len(labels), rate, form, f"test-{name}")
    if maker:
        info.desc().append_child_value("manufacturer", maker)
    channels = info.desc().append_child("channels")
    for label, unit in zip(labels, units):
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return pylsl.StreamOutlet(info)


def main():
    rng = np.random.default_rng(0)
    ended = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), ended.set()), daemon=True).start()
    out = {}
    if "eeg" in sys.argv:
        out["eeg"] = outlet("Test NIC2", "EEG", ["Fz", "Cz"], ["microvolts"] * 2, 500.0, "NeuroElectrics")
    if "emg" in sys.argv:
        out["emg"] = outlet("OpenSignals", "00:07:80:00:00:00", ["nSeq", "RAW", "RAW"], ["", "", ""], 1000.0, "PLUX")
    if "gaze" in sys.argv:
        out["gaze"] = outlet("Test Gaze", "Gaze", ["x", "y"], ["px", "px"], 200.0, form="double64")
    markers = outlet("Test Markers", "Markers", ["marker"], [""], 0.0, form="string") if "markers" in sys.argv else None
    shift = float(np.median([pylsl.local_clock() - time.perf_counter() for _ in range(99)]))
    begin = time.perf_counter()
    print(json.dumps({"begin": begin}), flush=True)
    sent, count = dict.fromkeys(out, 0), 0
    while not ended.wait(0.008):
        now = time.perf_counter()
        for kind, stream in out.items():
            n = int((now - begin - DELAY[kind] - rng.exponential(0.004)) * RATES[kind]) + 1
            if n <= sent[kind]:
                continue
            k = np.arange(sent[kind], n)
            sent[kind], t = n, k / RATES[kind]
            if kind == "eeg":                   # exact steps on a clock of its own, like NIC2
                stream.push_chunk(np.column_stack([t * SCALE, np.sin(t)]).tolist(), 5000.0 + k[-1] / 500.0)
            elif kind == "emg":                 # stamps made on arrival, like OpenSignals
                k = np.array([i for i in k if i not in LOST])
                if len(k):
                    counts = 32768 + np.round(8000 * np.sin(k / 50.0))
                    stream.push_chunk(np.column_stack([(FIRST + k) % 65536, counts, 65535 - counts]).tolist())
            else:                               # true times of every sample on the LSL clock
                stream.push_chunk(np.column_stack([t * SCALE, t / 3.0]).tolist(), (begin + t + shift).tolist())
        if markers and now - begin > 0.5 * (count + 1):
            count += 1
            at = time.perf_counter()
            markers.push_sample([f"at {at - begin:.6f}"], at + shift)
    if "last" in sys.argv:
        at = time.perf_counter()
        markers.push_sample([f"at {at - begin:.6f}"], at + shift)
        time.sleep(0.05)                        # LSL sends in the background; a program that ends sooner loses its marker
        print(json.dumps({"last": at - begin}), flush=True)


if __name__ == "__main__":
    main()
