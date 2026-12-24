# Trials and markers

## Trials

The trial runner shows tasks to the participant and stores when each one was on the screen.

1. **Study** page: turn on **Trials**, type one task per line, and set the repeats, the order and the times. The page shows how many trials there will be and how long they take.
2. **Record** page: click **Participant screen**. Move the new window to the monitor of the participant and click it once. It fills the screen and turns the sound on.
3. Press **Start recording**, then **Start the trials**.

Every trial has a rest with a cross in the middle of the screen, then the task as a large word, with a beep if you want.

![Participant screen](images/participant.png)

| Button | Key | Effect |
|---|---|---|
| **Pause** | | pauses after the present trial |
| **Next trial**, **Go on** | Space | starts the next trial, or goes on after a pause or a break |
| **Repeat this trial** | R | marks the trial as bad and adds the same task at the end of the list |
| **Stop** | | ends the trials; the recording goes on |

With **Next trial starts: When I press space** on the Study page, every trial waits for you.

You can start the trials again in the same recording: press **Start the trials** once more. The trial numbers go on counting, so every trial of a recording has its own number.

The cues are planned ahead. The participant screen shows each one at the planned moment and reports back when it was really visible. Both times are stored; `start_s` in `trials.csv` is the moment on the screen. The schedule and its random seed are stored too.

The monitor adds a constant delay of its own, typically 5 to 20 ms. For event-related potentials, measure it once with a photo sensor and subtract it.

## Markers

A marker is a label with a time. There are five ways to set one:

| Way | How |
|---|---|
| Button or key | **Record** page; name the buttons on the **Study** page, the keys 1 to 9 press them |
| Your own text | the field below the buttons |
| Lab Streaming Layer | every stream of type `Markers` on the network is recorded by itself: PsychoPy, Presentation, E-Prime, Unity, MATLAB and others |
| Web request | from any program on the same computer |
| Command line | `openbiorecorder record`: type a text and press Enter |

### From PsychoPy

[psychopy_markers.py](../examples/psychopy_markers.py) sends a marker at the exact moment of the screen refresh:

```python
from pylsl import StreamInfo, StreamOutlet, local_clock

outlet = StreamOutlet(StreamInfo("PsychoPy", "Markers", 1, 0, "string", "psychopy-1"))
window.callOnFlip(lambda: outlet.push_sample(["stimulus on"], local_clock()))
```

The app starts to listen when the sensors are connected, and shows the names of the programs below the marker buttons. Markers over LSL arrive with the time of the sending program, so their times stay exact when the network is slow.

### From any program

```
POST http://127.0.0.1:8765/api/marker
Content-Type: application/json

{"label": "stimulus on", "time": 1798128900.125, "detail": "left side"}
```

`time` is the Unix time of the event in seconds; without it, the marker gets the time of its arrival. `detail` is optional. Python: [send_markers_http.py](../examples/send_markers_http.py). MATLAB:

```matlab
webwrite('http://127.0.0.1:8765/api/marker', struct('label', 'stimulus on'), weboptions('MediaType', 'application/json'));
```

R:

```r
httr::POST("http://127.0.0.1:8765/api/marker", body = list(label = "stimulus on"), encode = "json")
```
