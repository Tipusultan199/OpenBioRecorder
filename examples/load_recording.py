"""Opens a recording and cuts it into trials.

    python examples/load_recording.py "C:/Users/me/OpenBioRecordings/My study/P01/2026-12-24_10-15-00"
"""
import sys

import openbiorecorder

session = openbiorecorder.load(sys.argv[1])
print(session)

for name, stream in session.streams.items():
    print(f"{name}: {len(stream.times)} samples, {stream.timing.rate:.2f} per second, {stream.timing.lost} missing, "
          f"channels {', '.join(stream.spec.channels)}")

print("\nMarkers and trials:")
print(session.events[["time_s", "kind", "label", "task"]].to_string(index=False, max_rows=20))

# every sensor has the same time axis, so one time window fits all of them
for trial in session.trials[session.trials["ok"]].itertuples():
    print(f"\nTrial {trial.trial}, {trial.task}, {trial.start_s:.3f} to {trial.end_s:.3f} s")
    for name, stream in session.streams.items():
        if stream.spec.rate:
            part = stream.window(trial.start_s, trial.end_s)        # a pandas table: time_s and the channels
            print(f"  {name}: {len(part)} samples")
