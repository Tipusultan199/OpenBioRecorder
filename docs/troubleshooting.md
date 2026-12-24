# Troubleshooting

The **Sensors** page says what each sensor is waiting for. `openbiorecorder find` lists all LSL streams and Neon phones on the network, `openbiorecorder check my_study.toml` tests the sensors of a study, and `openbiorecorder selftest` tests the installation with simulated sensors.

## Installation

**The start script asks for Python.** Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/). If the installer shows **Add python.exe to PATH**, tick it. Then start the script again.

**Several versions of Python are installed.** The start script takes Python 3.12 or 3.13 when they are there, otherwise the newest version. To choose another one, open a terminal in the folder and delete the folder `.venv` if it is there, type `py -3.13 -m venv .venv` with your version, and start the script.

**Windows asks whether the file may run.** Windows does this for every program from the internet. Choose **Run**, or **More info** and **Run anyway**.

**The preparation stops while it downloads packages.** Check the internet connection and start the script again; it continues where it stopped. In networks with a proxy, set it first: `set HTTPS_PROXY=http://proxy.example.org:8080` (Windows) or `export HTTPS_PROXY=...`.

**A package is missing.** The message shows the command that installs it. Copy the whole line into a terminal. In PowerShell, put `&` and a space in front of a line that begins with a quotation mark.

**Start from the beginning.** Delete the folder `.venv` next to the start script and start again. Recordings are stored elsewhere and stay as they are.

**The LSL library could not be loaded.** On macOS: `brew install labstreaminglayer/tap/lsl`. On Linux with an older system, install the package `liblsl` from the [releases of liblsl](https://github.com/sccn/liblsl/releases).

## LSL streams (Enobio, biosignalsplux and others)

**No LSL stream is on the network.**

1. The LSL output of the device program must be on and the measurement must be running. OpenSignals sends only while it records.
2. Windows asks once whether Python may use the network: allow it for private networks. To change this later, open **Windows Security**, **Firewall & network protection**, **Allow an app through firewall**, and tick Python and the device program.
3. With two computers, both must be in the same network. University and guest networks often separate the devices; a small router of your own solves this.

**The wrong stream is used.** Press **Search** and choose the stream from the list.

**Only some of the samples arrive.** Move the computer closer to the amplifier, and use a USB extension for the Bluetooth or WiFi adapter so that it has a free line of sight.

## Neon

**No phone was found.** Open the Companion app. The phone and the computer must be in the same WiFi. Type the address from the **Streaming** page of the app into the field **IP address of the phone**.

**The phone answers, but no gaze arrives.** Allow Python in the firewall for private networks. Some routers have a setting that separates WiFi devices (client isolation); turn it off or use a phone hotspot.

**The motion sensor sends no data.** Unplug the glasses from the phone for five seconds and plug them in again.

**Few gaze samples per second.** The phone is warm or busy. Take off its cover, close other apps and charge it before the session.

## Signals

**Strong mains hum.** Improve the contact of the electrodes, above all of reference and ground, and keep power cables, chargers and monitors away from the participant.

**No signal in a channel.** Check the electrode, the cable and the order of the channel names.

**All channels show the same signal.** The reference or the ground electrode has no contact.

## Recording

**The report warns about gaps.** Short gaps come from the radio link. The samples after a gap have their right times. For long gaps, see *Only some of the samples arrive*.

**The disk is full.** The recording stays in memory while you free some space, and is written as soon as the disk takes data again.

**The computer stopped during a recording.** Start the program and open the **Recordings** page. The recording is listed there; **Make files** makes its report and exports.

**The page does not open.** Open `http://127.0.0.1:8765` in the browser. When another program uses this number, start with `openbiorecorder --port 8900`.

## Questions

Open an [issue](https://github.com/Tipusultan199/OpenBioRecorder/issues) with the output of `openbiorecorder selftest`, the name of your device and the text on the Sensors page. Please leave participant data out.
