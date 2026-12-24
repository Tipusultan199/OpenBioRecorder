# Sync test

Wireless devices need some time before a sample reaches the computer, and no time stamp shows how long. The sync test measures this delay. It takes 25 seconds and needs two or three connected sensors.

## How to do it

1. Connect the sensors and open the **Sensors** page.
2. Hold one EEG electrode, one EMG electrode and the frame of the glasses together in one hand, so that they touch.
3. Press **Start (25 s)** and tap them with a fingertip about once per second, 15 to 20 times. Tap sharply and hold still in between.
4. The app shows the delay of each device. Press **Use these delays** to store them in the study.

Every tap is a short shock in all sensors at the same moment: a spike in the EEG and the EMG, and a jolt in the motion sensor of the glasses. The time between the shocks in the recording is the delay.

## The result

This is a result with the simulated sensors, whose true delays are 30 and 45 ms:

```
EEG arrives 29.1 ms after IMU (18 taps, spread 7.1 ms): set latency_ms = 29.1
EMG arrives 44.0 ms after IMU (12 taps, spread 8.7 ms): set latency_ms = 44.0
Between EEG and EMG this is right to about 3 ms, compared with the glasses to about 5 ms.
```

The motion sensor of the glasses is the reference. Without the glasses, the EEG is the reference for the EMG.

Repeat the test after you store the delays: they should now be close to zero. Do the test again when you change an amplifier, its settings or its radio connection.

From a normal recording with taps, the same result comes with `openbiorecorder synctest FOLDER`.

## When taps are missing

- Tap directly on the electrodes, not on the cables.
- Keep the muscles relaxed: strong EMG hides the taps.
- Wait half a second or more between two taps.
- Start the test again; every test is a recording of its own under the name `Sync test`.
