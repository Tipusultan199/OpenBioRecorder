# Timing

EEG, EMG and eye tracking devices each have their own clock, and their samples reach the computer late and in bursts. To compare the signals, every sample needs its true time on one clock. This page explains how OpenBioRecorder finds it and how accurate it is.

## One clock

All times are on the clock of the recording computer. Two times are stored for every sample: the time stamp of the device and the arrival at the computer. When a recording is opened, `time_s` is calculated from both. The raw times stay in the files.

Time stamps come in three kinds. The program recognises them by itself; the setting `timing` can fix the choice.

| Method | Time stamps | Devices | Treatment |
|---|---|---|---|
| `stamps` | on a clock that can be measured | Neon, most LSL programs | The difference between the two clocks is measured all through the recording with short round trips (Neon every 5 s, LSL every 2 s). A straight line through the measurements removes offset and drift. |
| `follow` | on the free clock of the amplifier | Enobio with NIC2 | The samples can arrive late but never early. The early edge of the arrival times shows how the clock drifts, and the program follows it. |
| `grid` | made when the samples arrive | biosignalsplux with OpenSignals, BrainFlow | The jitter of the transmission is removed by putting the samples back on an even grid. A sample counter, when the device sends one, shows every lost sample. |

Lost samples stay lost: the program finds the gap, gives the samples after it their right times, and shows the gap in the report. No values are made up.

## Accuracy

| Check | Result |
|---|---|
| 225 simulated recordings with clock drift, jitter, link stalls, lost samples and clock restarts; error that 99 % of the samples stay below | 0.7 ms in the typical recording, 6.4 ms or less in 95 % of the recordings |
| the same for devices with a sample counter | 0.5 ms in the typical recording, 6.3 ms at most |
| two programs over the real LSL library, streams with true time stamps | below 1 ms |
| LSL markers | below 2 ms |
| Neon: clock of the phone against the clock of the computer in real recordings | a straight line within 0.5 to 1.6 ms, drift 8.5 to 10.5 ppm |
| cues on the participant screen, 60 Hz | within 8.3 ms of the plan, half a screen refresh; the real moment is stored |

`python -m unittest tests.test_clock` repeats the most important timing checks on your computer.

## Constant delay

One part of the delay cannot be seen in any time stamp: the time that a wireless amplifier always needs before a sample reaches the computer, often 10 to 50 ms. The [sync test](sync_test.md) measures it in 25 seconds. The result is stored as `latency_ms`, and the times are moved back by it.

Do the sync test once for every set-up, and again after a change of the amplifier, its settings or its radio connection.

## Head motion of the Neon

The phone stamps the head motion 11 to 14 ms after its arrival at the computer. The program recognises stamps that cannot be true and moves them back. It also accounts for the 8 ms that the phone needs to read the sensor and to send the data. In eight long recordings, the rotations of the head and the eyes then agree to about 5 ms. The report names the correction.

## What helps

- Connect devices by cable or with a WiFi router of your own where possible.
- Keep the computer close to the amplifier, and power banks and phones away from it.
- Record for at least two minutes. Short recordings give the program less time to see the drift of a clock.
- Read the report after every session: measured rate, jitter, drift, lost samples and the longest gap of every sensor.
