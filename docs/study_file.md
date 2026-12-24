# The study file

All settings of a study are in one small text file in the [TOML](https://toml.io) format. The app writes it for you: **Study** page, **Save as file**. You can also write it by hand, starting with `openbiorecorder new my_study.toml` or one of the [examples](../examples/studies).

Only the settings that differ from the usual values need to be in the file. This is a complete study with one sensor:

```toml
name = "EEG only"

[eeg]
use = true
device = "lsl"
```

`openbiorecorder --study my_study.toml` opens the app with this file; changes on the pages are saved in it. A copy of all settings is stored in `session.json` of every recording.

## General

| Setting | Usual value | Meaning |
|---|---|---|
| `name` | `"My study"` | name of the study, also the name of its folder |
| `markers` | `["Marker 1", "Marker 2", "Marker 3"]` | marker buttons, at most 9; the keys 1 to 9 press them |

## Sensors: `[eeg]`, `[emg]`, `[eye]`

| Setting | Usual value | Meaning |
|---|---|---|
| `use` | `false` | `true` turns the sensor on |
| `device` | `"lsl"`, for `eye` `"neon"` | how it is connected, see below |
| `stream` | `""` | LSL: name of the stream; empty: the first one that fits |
| `address` | `""` | Neon: address of the phone; biosignalsplux: Bluetooth address; BrainFlow: port or address; empty: search |
| `board` | `""` | BrainFlow: name of the board, for example `"CYTON_BOARD"` |
| `rate` | `0.0` | samples per second for `plux` and `simulated`; 0: the usual rate |
| `channels` | `[]` | your own channel names, in the order of the device |
| `convert` | `"auto"` | EMG: `"plux-emg"` turns 16-bit numbers into millivolts, `"none"` keeps the numbers, `"auto"` recognises biosignalsplux |
| `timing` | `"auto"` | `"stamps"`, `"follow"` or `"grid"`, see [Timing](timing.md) |
| `latency_ms` | `0.0` | constant delay of the device; the [sync test](sync_test.md) measures it |
| `record_on_phone` | `false` | Neon: also record on the phone, with the scene video |

Devices:

| `device` | For | Meaning |
|---|---|---|
| `"lsl"` | eeg, emg, eye | any program that sends over the Lab Streaming Layer |
| `"neon"` | eye | Pupil Labs Neon glasses |
| `"plux"` | emg | biosignalsplux hub, directly |
| `"brainflow"` | eeg, emg | OpenBCI and other boards |
| `"simulated"` | eeg, emg, eye | for practice and tests |

## Trials: `[trials]`

| Setting | Usual value | Meaning |
|---|---|---|
| `use` | `false` | `true` shows the trials on the Record page |
| `tasks` | `["Task A", "Task B"]` | the words that the participant sees |
| `repeats` | `10` | how often each task comes |
| `order` | `"random"` | `"random"`: every task once per round, in random order; `"blocks"`: A A A B B B; `"listed"`: A B A B |
| `first_rest_s` | `5.0` | time before the rest of the first trial, with the instructions on the screen |
| `rest_s` | `3.0` | rest before every cue |
| `rest_extra_s` | `1.0` | a random extra rest up to this long |
| `cue_s` | `4.0` | how long the task stays on the screen |
| `break_every` | `0` | a break after this many trials; 0: no breaks |
| `start` | `"automatic"` | `"manual"`: you start every trial with the space bar |
| `sound` | `true` | a beep with every cue |
| `instructions` | a short sentence | shown before the first trial |

## Files: `[recording]`

| Setting | Usual value | Meaning |
|---|---|---|
| `folder` | `""` | where the recordings go; empty: `OpenBioRecordings` in your home folder |
| `exports` | `["csv"]` | made after every recording: `"csv"`, `"merged"`, `"trials"`, `"xdf"`, `"mat"`, `"imotions"` |
| `lsl_markers` | `true` | record the LSL markers of all programs on the network |
