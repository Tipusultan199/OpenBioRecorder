# Contributing

Thank you for helping. Three things are especially useful:

- **A report about your device.** Open an [issue](https://github.com/Tipusultan199/OpenBioRecorder/issues) with the name of the device, the version of its program, your operating system, and the table **Sensors** from the report of a short recording.
- **A question that the documentation leaves open.** It shows what to explain better.
- **Code**, for example a connection to a new device ([how](docs/devices.md#any-other-device)).

Please keep participant data out of issues and pull requests. A recording of yourself or of the simulated sensors shows a problem just as well.

## Work on the code

```
git clone https://github.com/Tipusultan199/OpenBioRecorder
cd OpenBioRecorder
python -m venv .venv
.venv\Scripts\activate              (macOS and Linux: source .venv/bin/activate)
pip install -e ".[neon,matlab]"
python -m unittest
```

The tests take about two minutes. They use simulated sensors, a stand-in for the Neon phone and LSL streams that stay on your computer. Single parts run faster:

```
python -m unittest tests.test_clock         timing
python -m unittest tests.test_files         files, exports, crash recovery
python -m unittest tests.test_study         settings, trials, sync test, signal checks
python -m unittest tests.test_rig           every combination of sensors
python -m unittest tests.test_app           the app and the command line
python -m unittest tests.test_lsl           LSL
python -m unittest tests.test_neon          Pupil Labs Neon
python -m unittest tests.test_devices       biosignalsplux and BrainFlow
```

## The parts

| File in `src/openbiorecorder` | Task |
|---|---|
| `sources/` | one file per kind of device: connect, read, reconnect |
| `rig.py` | holds the connected sensors and runs the recording |
| `recorder.py` | writes the files |
| `clock.py` | puts all samples on one clock |
| `session.py` | opens a recording |
| `export.py`, `xdf.py` | converts it |
| `report.py`, `quality.py` | checks and report |
| `trials.py`, `synctest.py`, `study.py` | trials, sync test, settings |
| `web/` | the app: a small server and its pages, without outside libraries |
| `cli.py` | the command line |

A change is ready when it has a test, the documentation is up to date, and `python -m unittest` passes.
