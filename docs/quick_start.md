# Quick start

From the download to the first recording in about ten minutes. No programming is needed.

## 1. Install

You need a computer with Windows 10 or 11 and [Python 3.10 or newer](https://www.python.org/downloads/). If the Python installer shows **Add python.exe to PATH**, tick it.

1. On the [project page](https://github.com/Tipusultan199/OpenBioRecorder), click **Code**, then **Download ZIP**, and unpack the file.
2. Double-click `start_windows.bat`.

The first start downloads the Python packages, which takes a few minutes. After that the program starts in seconds and opens in your browser. Everything runs on your own computer; no data leave it.

**Update**: download the ZIP again and start the new copy. Your settings and recordings are kept in your home folder, so they stay.

macOS and Linux are experimental: open a terminal in the folder and type `./start_mac_linux.sh`. On macOS, sensors that use LSL need one more library: `brew install labstreaminglayer/tap/lsl`.

If you work with pip:

```
pip install "openbiorecorder[neon,matlab] @ https://github.com/Tipusultan199/OpenBioRecorder/archive/refs/heads/main.zip"
openbiorecorder
```

The app needs no commands. Where this documentation shows one, it writes `openbiorecorder` for the program. If you use the start script, right-click an empty place in the folder, choose **Open in Terminal**, and type `.\start_windows.bat` in its place, for example `.\start_windows.bat selftest`.

## 2. Practise with simulated sensors

Double-click `start_windows_demo.bat`, or type `openbiorecorder demo` if you installed with pip. The app opens with a simulated person who wears all three sensors. Click through a whole session: start a recording, start the trials, set a few markers, stop, and look at the report. Everything works the same with real devices.

## 3. Connect your sensors

Open the **Sensors** page.

![Sensors page](images/sensors.png)

1. Turn on the sensors you use: one, two or all three.
2. Choose the device of each one. [Devices](devices.md) shows the steps for Enobio, biosignalsplux, Pupil Labs Neon, OpenBCI and others.
3. Wait for the green marks. The signals appear below, and the program says what to do when an electrode is loose, mains hum is strong or the glasses are not worn.

With two or three sensors, do the [sync test](sync_test.md) once per set-up. It takes 25 seconds and measures the constant delay of each device.

## 4. Describe the study

On the **Study** page, give the study a name, choose the files you want after every recording, and name your marker buttons. If participants should follow tasks, turn on **Trials** and fill in the list.

![Study page](images/study.png)

The settings are kept for the next time. **Save as file** gives you a small text file that you can share or keep with the data ([all settings](study_file.md)).

## 5. Record

![Record page](images/record.png)

1. Type the code of the participant, for example `P01`, and press **Start recording**.
2. With trials: click **Participant screen**, move that window to the participant's monitor and click it once. Then press **Start the trials**.
3. Set markers with the buttons or the keys 1 to 9.
4. Press **Stop recording**. The report and the files are ready a few seconds later on the **Recordings** page.

Do a one-minute test recording before the first participant and open its report. It shows the whole recording of every sensor, lost samples, gaps and the measured sampling rates.

![Report](images/report.png)

## 6. Use the data

Recordings are in the folder `OpenBioRecordings` in your home folder. [Files of a recording](files.md) explains every file. In Python:

```python
import openbiorecorder

session = openbiorecorder.load("OpenBioRecordings/My study/P01/2026-12-24_10-15-00")
session["emg"]      # a pandas table: time_s and one column per channel
session.trials      # one row per trial
```

## Without the browser

The same study file works on the command line:

```
openbiorecorder new my_study.toml               write a study file
openbiorecorder check my_study.toml             connect the sensors and check the signals
openbiorecorder record my_study.toml -p P01     record until Ctrl+C; every line you type is a marker
openbiorecorder info FOLDER                     what a recording contains
openbiorecorder export FOLDER --to merged xdf   convert a recording
```

`openbiorecorder --help` lists all commands.
