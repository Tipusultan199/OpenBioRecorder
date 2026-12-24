"""A PsychoPy experiment that marks the exact moment of every picture change.

Start a recording in OpenBioRecorder, then run this file in PsychoPy.
"""
from psychopy import core, visual
from pylsl import StreamInfo, StreamOutlet, local_clock

outlet = StreamOutlet(StreamInfo("PsychoPy", "Markers", 1, 0, "string", "psychopy-1"))
window = visual.Window(fullscr=True, color="black")
text = visual.TextStim(window, height=0.2)


def show(words: str, seconds: float) -> None:
    text.text = words
    text.draw()
    window.callOnFlip(lambda: outlet.push_sample([words], local_clock()))      # the time of the screen refresh
    window.flip()
    core.wait(seconds)


for task in ["Left", "Right", "Left", "Right"]:
    show("+", 2.0)
    show(task, 3.0)
window.close()
core.quit()
