"""Sends markers over LSL. The app records every LSL stream of type "Markers" on the network by itself.

    python examples/send_markers_lsl.py
"""
import time

from pylsl import StreamInfo, StreamOutlet, local_clock

outlet = StreamOutlet(StreamInfo("My experiment", "Markers", 1, 0, "string", "my-experiment-1"))
print("Waiting for OpenBioRecorder ...")
while not outlet.wait_for_consumers(1.0):
    pass

for k in range(5):
    outlet.push_sample([f"stimulus {k + 1}"], local_clock())
    print("sent marker", k + 1)
    time.sleep(1.0)
time.sleep(0.5)                             # LSL sends in the background: let the last marker leave
