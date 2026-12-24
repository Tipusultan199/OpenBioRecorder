# OpenBioRecorder

**Record EEG, EMG and eye tracking together, on one clock. With one sensor, any two, or all three. Free and open source.**

OpenBioRecorder is an open-source alternative to paid recording software such as iMotions. Everyone who has these sensors can collect data with it: no licence fee, no account, no programming. It connects to your devices, shows the live signals, guides the participant through the trials and stores everything in open files. It runs in the browser of your own computer, and the data stay there.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/record_dark.png">
  <img src="docs/images/record.png" alt="The Record page: participant, trials and markers on the left, live EEG, EMG and gaze signals on the right">
</picture>

## Sensors

Use one of them, two, or all three.

| Sensor | Device | How it connects |
|---|---|---|
| EEG | Enobio, Starstim | NIC2, the free program of Neuroelectrics |
| EMG | biosignalsplux | OpenSignals, the free program of PLUX |
| Eye tracking | Pupil Labs Neon | the Neon Companion app on the phone of the glasses |
| EEG, EMG, eye tracking | every other device whose program sends over the [Lab Streaming Layer](https://labstreaminglayer.org) (LSL) | its own program |
| EEG, EMG | OpenBCI, Muse, Unicorn and other boards | directly, through [BrainFlow](https://brainflow.org) (experimental) |

[Devices](docs/devices.md) shows the steps for each one.

## What it does

| Function | Details |
|---|---|
| **One clock** | Every sample gets its time on the clock of the recording computer. Clock drift, transmission jitter, lost samples and constant delays are measured and corrected. |
| **Trials** | Shows the tasks to the participant and stores the moment each one was on the screen. |
| **Markers** | From buttons, keys, PsychoPy, MATLAB, Unity, R or any other program. |
| **Checks** | Tells you during the session when an electrode is loose, mains hum is strong or samples are missing, and writes a report after every recording. |
| **Open files** | One table per sensor, one table with all sensors, one table per trial, XDF, MATLAB, and tables with the column names of iMotions exports. |
| **Safe recordings** | The data are written twice per second. After a power cut, everything up to the last seconds is there. |

## Use it for your work

| Field | What you can record |
|---|---|
| Neuroscience, psychology | Brain, muscle and eye responses to tasks, pictures or sounds, with the time of every trial |
| Brain–computer interfaces (BCI) | Labelled EEG and EMG trials to train and test models |
| Human–robot interaction (HRI) | Gaze, muscle activity and EEG while a person works with a robot; the robot program sends its events as markers |
| Human–computer interaction (HCI), usability | Gaze, EEG and muscle activity while people use an app, a website or a game |
| Rehabilitation, sports science, ergonomics | Muscle activity during exercises or work, together with where the person looks |
| Machine learning | Data sets from several sensors on one time axis, as CSV, MATLAB or XDF files |
| Teaching | Lab courses with real sensors, or with simulated ones on every computer |

## Install

You need Windows 10 or 11 and [Python 3.10 or newer](https://www.python.org/downloads/). If the Python installer shows **Add python.exe to PATH**, tick it.

1. Click **Code**, then **Download ZIP** on this page, and unpack the file.
2. Double-click `start_windows.bat`.

The first start prepares everything, which takes a few minutes. Then the app opens in your browser.

With pip:

```
pip install "openbiorecorder[neon,matlab] @ https://github.com/Tipusultan199/OpenBioRecorder/archive/refs/heads/main.zip"
openbiorecorder
```

macOS and Linux (experimental): run `./start_mac_linux.sh` in a terminal. On macOS, sensors that use LSL need one more library: `brew install labstreaminglayer/tap/lsl`.

## Try it without hardware

Double-click `start_windows_demo.bat`, or type `openbiorecorder demo` if you installed with pip. A simulated person wears all three sensors, so you can practise a whole session and see all files before the first participant comes.

## A recording in five steps

1. **Sensors**: turn on the sensors you use, choose the devices and wait for the green marks.
2. **Sync test**: tap the electrodes and the glasses together for 25 seconds, once per set-up. This measures the constant delay of each device.
3. **Study**: name the study, list the tasks and choose the files you want.
4. **Record**: type the code of the participant and press **Start recording**.
5. **Recordings**: open the report and the files.

The [quick start](docs/quick_start.md) shows every step with pictures.

## Use the data

```python
import openbiorecorder

session = openbiorecorder.load("OpenBioRecordings/My study/P01/2026-12-24_10-15-00")

session["eeg"]                              # a pandas table: time_s and one column per channel
session.stream("emg").window(12.0, 15.0)    # three seconds of EMG
session.trials                              # task, start and end of every trial
```

All tables have the same time axis, so one time window fits every sensor. [Files of a recording](docs/files.md) explains each file, and [examples](examples) has scripts for Python, MATLAB and PsychoPy.

## Accuracy

| Check | Result |
|---|---|
| Sample times in 225 simulated recordings with drift, jitter, link stalls and lost samples (error that 99 % of the samples stay below) | 0.7 ms in the typical recording, 6.4 ms or less in 95 % of the recordings |
| Streams with true time stamps, sent by another program over LSL | below 1 ms |
| Markers over LSL | below 2 ms |
| Clock of the Neon phone in real recordings | a straight line within 0.5 to 1.6 ms |
| Cues on the participant screen | within half a screen refresh of the plan; the real moment is stored |

[Timing](docs/timing.md) explains the method.

## Tests

| Part | Tested with |
|---|---|
| App, trials, exports, crash recovery | more than 100 automatic tests on Windows 11 with Python 3.12 and 3.13 |
| LSL connection | the real LSL library and separate programs that send like NIC2 and OpenSignals |
| Neon connection | the library of Pupil Labs and a stand-in for the phone; the timing also with time stamps of real recordings |
| BrainFlow, biosignalsplux without OpenSignals | stand-ins for both libraries |

This is the first public version. The next step is a series of recordings with the real devices. Make a short test recording with yours, look at the report, and [tell us how it went](https://github.com/Tipusultan199/OpenBioRecorder/issues).

## Documentation

- [Quick start](docs/quick_start.md): from the download to the first recording
- [Devices](docs/devices.md): how to connect each device, and how to add a new one
- [Trials and markers](docs/trials_and_markers.md)
- [Sync test](docs/sync_test.md)
- [Files of a recording](docs/files.md)
- [Timing](docs/timing.md)
- [Settings of a study](docs/study_file.md)
- [Troubleshooting](docs/troubleshooting.md)

## Open source

OpenBioRecorder is open source under the [MIT licence](LICENSE). You can use, change and share it freely, also in commercial projects.

Reports about devices, questions and code are welcome: [how to contribute](CONTRIBUTING.md).

## Cite

If OpenBioRecorder helps your research, please cite it. GitHub shows the reference under **Cite this repository**; it is also in [CITATION.cff](CITATION.cff).

## Notes

OpenBioRecorder is made for research and teaching, not for medical diagnosis. It is an independent project. It builds on the [Lab Streaming Layer](https://labstreaminglayer.org), the [Pupil Labs Realtime API](https://github.com/pupil-labs/realtime-python-api) and [BrainFlow](https://brainflow.org). iMotions, Enobio, Starstim, NIC2, biosignalsplux, OpenSignals, Pupil Labs, Neon and OpenBCI are names of their respective owners.

**Keywords:** EEG recording software, EMG recording software, eye tracking software, electroencephalography, electromyography, gaze, pupil size, biosignals, physiological signals, psychophysiology, multimodal data collection, data acquisition, sensor synchronization, event markers, Lab Streaming Layer (LSL), XDF, brain–computer interface, human–computer interaction, human–robot interaction, Enobio, biosignalsplux, Pupil Labs Neon, OpenBCI, Python, Windows, open source, iMotions alternative
