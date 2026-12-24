# Devices

| Sensor | Device | Connection | Status |
|---|---|---|---|
| EEG | Enobio, Starstim (Neuroelectrics) | NIC2 over LSL | ready |
| EEG, EMG | OpenBCI, Muse, Unicorn, BrainBit and other boards | [BrainFlow](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html) | experimental |
| EMG | biosignalsplux | OpenSignals over LSL | ready |
| EMG | biosignalsplux | directly, without OpenSignals | experimental |
| Eye tracking | Pupil Labs Neon | directly over the network | ready |
| Any | every program that sends EEG, EMG or gaze over LSL | [Lab Streaming Layer](https://labstreaminglayer.org) | ready |
| Any | simulated sensors | built in | ready |

**Ready** connections are tested with the original LSL and Pupil Labs libraries and with programs that send like the devices do. **Experimental** connections are tested with stand-ins for the libraries. Before a study, make a short test recording with your own devices and read its report.

The programs of the makers come with the devices or can be downloaded free of charge: [NIC2](https://www.neuroelectrics.com/nic2) for Enobio and Starstim, [OpenSignals](https://www.pluxbiosignals.com/pages/opensignals) for biosignalsplux, and the Neon Companion app on the phone of the glasses.

LSL, the Lab Streaming Layer, is a free standard for sending measurements between programs and computers. Most EEG, EMG and eye tracking programs can use it. The sending program and OpenBioRecorder can run on the same computer or on two computers in the same network.

For every sensor you can type your own channel names, separated by commas, in the order of the channels.

## Enobio and Starstim

1. Connect the amplifier in NIC2 as usual.
2. In the EEG settings of NIC2, give the LSL stream a name. NIC2 sends the EEG over LSL while the signals are running.
3. In OpenBioRecorder, turn on **EEG** and choose **EEG program with LSL output**. The first EEG stream on the network is used; choose another one from the list after **Search**.

NIC2 stamps the samples with the clock of the amplifier. OpenBioRecorder follows this clock and removes its drift ([how](timing.md)).

## biosignalsplux with OpenSignals

1. Connect the hub in OpenSignals. Set 16 bit and, for EMG, 1000 Hz or more.
2. In the settings of OpenSignals, open the tab **Integrations** and tick **Lab Streaming Layer**.
3. Press the red record button in OpenSignals. The stream begins with the recording of OpenSignals.
4. In OpenBioRecorder, turn on **EMG** and choose **EMG program with LSL output**.

If OpenSignals sends its sequence number (`nSeq`) with the data, the program uses it to find every lost sample. The raw 16-bit numbers of the EMG sensors become millivolts by themselves: EMG = (n / 65536 - 0.5) x 3 mV. The raw numbers stay in the recording.

## biosignalsplux directly (experimental)

This connection works without OpenSignals. It needs the Python library of the maker, which is free but not part of this project:

1. Open [github.com/pluxbiosignals/python-samples](https://github.com/pluxbiosignals/python-samples) and find the folder for your system and Python version. For Windows there are folders for Python 3.7 to 3.10 and 3.13. The start script prefers Python 3.12; [Troubleshooting](troubleshooting.md#installation) shows how to choose 3.13.
2. Copy the file `plux.pyd` (Windows) or `plux.so` (macOS, Linux) into the folder `.openbiorecorder/plux` in your home folder.
3. Turn on **EMG** and choose **biosignalsplux directly**. Type the address from the back of the hub, or leave it empty to search.

The sensors sit in the ports 1, 2, 3 ... of the hub, in the order of your channel names.

## Pupil Labs Neon

1. Open the Neon Companion app and plug the glasses into the phone.
2. Connect the phone and the computer to the same WiFi. A router or hotspot of your own gives the steadiest connection.
3. In OpenBioRecorder, turn on **Eye tracking** and choose **Pupil Labs Neon**. The program searches the network for the phone. You can also type the address that the app shows on its **Streaming** page.

These data are recorded:

- gaze in pixels of the scene camera, and whether the glasses are worn;
- pupil size, eyeball position and eyelid opening, when eye state is turned on in the settings of the app;
- head motion: gyroscope, accelerometer and orientation;
- fixations, saccades and blinks.

**Also record on the phone** starts and stops a recording on the phone together with yours and sends all markers there. That recording has the scene video.

Of the 200 gaze samples per second, the phone sends 150 to 197, depending on its temperature and load. The report shows the number. Charge the phone before the session, keep it cool and close other apps.

## OpenBCI and other BrainFlow boards (experimental)

1. Install the package once: `pip install brainflow`. With the start scripts: `.venv\Scripts\python.exe -m pip install brainflow` on Windows, `.venv/bin/python -m pip install brainflow` on macOS and Linux.
2. Turn on **EEG** or **EMG**, choose **Board through BrainFlow** and type the name of the board, for example `CYTON_BOARD` or `GANGLION_NATIVE_BOARD`. The [list of boards](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html) has all names.
3. Type the address if the board needs one:

| Address | Example |
|---|---|
| serial port | `COM3`, `/dev/ttyUSB0` |
| IP address with port | `192.168.4.1:6677` |
| Bluetooth address | `00:11:22:33:44:55` |
| device name or serial number | `UN-2020.01.01` |

## Any other device

If the program of the device can send over LSL, choose **LSL**. The type of the stream should be `EEG` or `EMG`; for eye tracking its name or type should contain `gaze`, `eye` or `pupil`. Other streams can be chosen by name after **Search**.

To connect a device in Python, write a class with one method. This is a complete example:

```python
from openbiorecorder import StreamSpec
from openbiorecorder.sources.base import Source

class MyAmplifier(Source):
    def connection(self):
        device = my_driver.open(self.settings.address)
        feed = self.open(StreamSpec("emg", "EMG", "My amplifier", ["Flexor", "Extensor"], ["mV", "mV"], rate=1000.0))
        while not self.stopping.is_set():
            times, values = device.read()       # n time stamps, n x 2 values
            feed.push(times, values)
            self.say("on", "Receiving my amplifier")
```

The base class runs it in a thread and connects again after a loss. Add the class to `sources/__init__.py` and its name to `DEVICES` in `study.py`. Contributions of tested devices are welcome.
