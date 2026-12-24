# Files of a recording

Every recording has a folder of its own: study, participant, date and time.

```
OpenBioRecordings/
  My study/
    P01/
      2026-12-24_10-15-00/
        report.html            the whole recording at a glance; opens in every browser
        session.json           study settings, devices, channels, start and stop time
        events.csv             markers, trials and messages, with their times
        streams/               the data as they came from the devices
          eeg.csv  emg.csv  gaze.csv  imu.csv  eye_events.csv
        clock.csv              measured differences between the clocks
        aligned/               one table per sensor, on one time axis, in physical units
          eeg.csv  emg.csv  gaze.csv  imu.csv  eye_events.csv
          trials.csv  columns.csv
```

`streams/`, `events.csv`, `clock.csv` and `session.json` are the recording itself. All other files are made from them and can be made again at any time: on the **Recordings** page with **Make files**, or with `openbiorecorder export`.

The data are written twice per second and forced to the disk every five seconds. When the computer or the program stops in the middle of a recording, everything up to the last seconds is there, and the recording opens like any other.

## Exports

| Name | Files | For |
|---|---|---|
| `csv` | `aligned/*.csv` | analysis of single sensors in Python, R, MATLAB or Excel |
| `merged` | `merged.csv` | all sensors in one table, with columns for blink, trial, task and marker |
| `trials` | `trials/001_Reach_01.csv` ... | the merged table cut into one file per trial, 1 s before the cue to 1 s after the end |
| `xdf` | one `.xdf` file | EEGLAB, FieldTrip, MNELAB, pyxdf |
| `mat` | one `.mat` file | MATLAB, see [load_recording.m](../examples/load_recording.m) |
| `imotions` | `imotions_layout/*.csv` | analysis code that was written for the CSV files of iMotions: the same column names |

`time_s` is the time in seconds since the start of the recording. It is the same clock in all files.

`merged` uses the rate of the fastest sensor, so that no detail is lost. Slower sensors are interpolated, faster ones averaged. Cells stay empty where a sensor lost samples. A lower rate makes the file smaller:

```
openbiorecorder export FOLDER --to merged --rate 200
openbiorecorder export FOLDER --to trials --before 0.5 --after 0 --names "{task}_{repeat:02d}"
```

Names can use `{number}`, `{task}`, `{task_number}` and `{repeat}`.

Sizes for 8 EEG channels at 500 Hz, 4 EMG channels at 1000 Hz and the glasses: the recording takes about 0.5 GB per hour, `merged` at 1000 Hz about 1 GB per hour.

### XDF

The times in the XDF file are already exact, so the smoothing in the loading program can stay off:

```python
streams, header = pyxdf.load_xdf(path, dejitter_timestamps=False)
```

```matlab
streams = load_xdf(file, 'HandleJitterRemoval', false);
```

Lost samples are rows of NaN, so every sample keeps its place, also in programs that smooth the times.

## Columns

`columns.csv` lists every column of the aligned tables with its unit and the measured rate.

**eeg, emg**: one column per channel, named like your electrodes or muscles.

**gaze** (Neon): `x`, `y` in pixels of the scene camera; `worn`; with eye state `pupil_diameter_left/right` (mm), `eyeball_center_*` (mm), `optical_axis_*`, `eyelid_angle_*` (rad), `eyelid_aperture_left/right` (mm).

**imu** (Neon): `gyro_x/y/z` (degrees per second), `acc_x/y/z` (g), `quaternion_w/x/y/z`.

**eye_events** (Neon): `event` 0 saccade, 1 fixation, 4 blink; `start_s` and `end_s`; positions, amplitudes and velocities.

**trials**: `trial`, `task`, `start_s` (the moment the cue was on the screen), `end_s`, `planned_s`, `shown_s`, `ok` (`False` for trials that were marked as bad or not finished).

**events**: `time_s`, `kind`, `label`, `trial`, `task`, `detail`. The kinds are `marker` (buttons, keys, web requests), `lsl` (LSL markers), `trial` (trial runner) and `system`.

## The raw tables

The files in `streams/` start with `t_device`, the time stamp of the device, and `t_arrival`, the moment the sample reached this computer. Devices with a sample counter have a third column `counter`. Both times stay in the recording, so that the alignment can be checked and repeated. [Timing](timing.md) explains how `time_s` is made from them.

## In Python

```python
import openbiorecorder

session = openbiorecorder.load(folder)
session["eeg"]                              # table: time_s and the channels
session.stream("eeg").window(12.0, 15.0)    # only this time window
session.stream("eeg").timing                # rate, jitter, drift, lost samples, gaps
session.events
session.trials
session.unix(12.5)                          # wall-clock time (Unix seconds) of a moment
```

A longer example: [load_recording.py](../examples/load_recording.py).
