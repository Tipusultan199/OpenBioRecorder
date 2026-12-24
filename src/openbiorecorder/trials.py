"""The trial runner: tells the participant what to do and when, and stores the exact times.

The cues are planned ahead of time. The participant screen receives the plan about a second before a cue, shows it at
the planned moment and reports back when it was really on the screen, so a slow computer cannot blur the cue times.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import clock
from .study import Trials


@dataclass
class Trial:
    number: int
    task: str
    rest_s: float               # rest before the cue


def make_schedule(settings: Trials, rng: np.random.Generator, first: int = 1) -> list[Trial]:
    """The list of trials in the order of the study. ``first`` is the number of the first one."""
    tasks = [t.strip() for t in settings.tasks if t.strip()]
    if settings.order == "blocks":
        names = [task for task in tasks for _ in range(settings.repeats)]
    elif settings.order == "listed":
        names = tasks * settings.repeats
    else:                                       # every task once per round; never the same task twice in a row
        names = []
        for _ in range(settings.repeats):
            turn = [tasks[k] for k in rng.permutation(len(tasks))]
            if names and len(set(tasks)) > 1 and turn[0] == names[-1]:
                turn = turn[1:] + turn[:1]
            names += turn
    return [Trial(first + k, name, settings.rest_s + settings.rest_extra_s * float(rng.random()))
            for k, name in enumerate(names)]


class TrialRunner:
    """Runs the trials of a study in its own thread."""

    def __init__(self, rig, settings: Trials, seed: int | None = None, first: int = 1):
        self.rig, self.settings = rig, settings
        self.seed = int(np.random.SeedSequence().entropy % 2 ** 31) if seed is None else seed
        self.rng = np.random.default_rng(self.seed)
        self.first = first                      # goes on counting when the trials are started again in one recording
        self.trials = make_schedule(settings, self.rng, first)
        self.at = -1                            # the trial that runs or ran last, counted from 0
        self.state = "ready"                    # ready, rest, cue, waiting, break, paused, finished, stopped
        self.until = 0.0                        # when the present state ends
        self.bad: set[int] = set()
        self._plan: list[dict] = []             # what the participant screen shows, with times
        self._items = 0
        self._go = threading.Event()
        self._stop = threading.Event()
        self._pause = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="trials", daemon=True)

    # -------------------------------------------------------------------------------------------------- the buttons
    def start(self) -> None:
        self.rig.event(clock.now(), "trial", "schedule", detail=f"{len(self.trials)} trials, order {self.settings.order}, "
                                                                f"seed {self.seed}")
        self.state = "rest"                     # running from now on, also before the thread has begun
        self._thread.start()

    def go(self) -> None:
        """Starts the next trial, ends a break or a pause."""
        self._pause = False
        self._go.set()

    def pause(self) -> None:
        """Pauses after the present trial."""
        self._pause = True

    def repeat(self) -> None:
        """Marks the present (or last) trial as bad and puts the same task at the end of the list."""
        with self._lock:
            if self.at < 0 or self.trials[self.at].number in self.bad:
                return
            trial = self.trials[self.at]
            self.bad.add(trial.number)
            rest = self.settings.rest_s + self.settings.rest_extra_s * float(self.rng.random())
            self.trials.append(Trial(self.trials[-1].number + 1, trial.task, rest))
        self.rig.event(clock.now(), "trial", "bad", trial.number, trial.task, "to be repeated")

    def stop(self) -> None:
        self._stop.set()
        self._go.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=3.0)

    @property
    def running(self) -> bool:
        return self.state not in ("ready", "finished", "stopped")

    @property
    def next_number(self) -> int:
        """The number after the last trial that was shown."""
        return self.trials[self.at].number + 1 if self.at >= 0 else self.first

    # --------------------------------------------------------------------------------------- the participant screen
    def screen(self) -> list[dict]:
        """What to show and when: {id, at, kind, text, sound}. The last one whose time has come is on the screen."""
        with self._lock:
            return [dict(item) for item in self._plan[-6:]]

    def shown(self, item: int, t_host: float) -> None:
        """The participant screen reports when a cue was really visible."""
        with self._lock:
            found = next((i for i in self._plan if i["id"] == item), None)
            if found is None or found["kind"] != "cue" or found.get("reported"):
                return
            found["reported"] = True
        late = 1000.0 * (t_host - found["at"])
        self.rig.event(t_host, "trial", "cue_shown", found["trial"], found["text"],
                       f"{abs(late):.1f} ms {'after' if late >= 0 else 'before'} the plan")

    def _show(self, kind: str, text: str, at: float, trial: int = 0) -> None:
        with self._lock:
            self._items += 1
            self._plan = [i for i in self._plan if i["at"] <= clock.now() or i["at"] < at][-20:]
            self._plan.append({"id": self._items, "at": at, "kind": kind, "text": text, "trial": trial,
                               "sound": bool(self.settings.sound and kind == "cue")})

    # -------------------------------------------------------------------------------------------------- the thread
    def _sleep(self, until: float) -> bool:
        """Waits for a moment; False when the trials were stopped."""
        while not self._stop.is_set():
            left = until - clock.now()
            if left <= 0:
                return True
            self._stop.wait(min(left, 0.2) if left > 0.004 else 0.0005)
        return False

    def _wait_for_go(self, state: str, text: str) -> bool:
        self._go.clear()
        self.state, self.until = state, 0.0
        self._show(state, text, clock.now())
        while not self._go.wait(0.1):
            pass
        return not self._stop.is_set()

    def _run(self) -> None:
        try:
            self._trials()
        except Exception as problem:
            self.rig.note("trials", "problem", f"The trials stopped: {problem}")
        if self._stop.is_set():
            self.state = "stopped"
            if 0 <= self.at and self._open:
                trial = self.trials[self.at]
                self.rig.event(clock.now(), "trial", "bad", trial.number, trial.task, "stopped")
            self._show("end", "", clock.now())

    def _trials(self) -> None:
        s = self.settings
        self._open = False
        self._show("text", s.instructions, clock.now())
        t = clock.now() + s.first_rest_s                # the first cue comes after this and the rest of the trial
        self.state, self.until = "rest", t
        k = 0
        while k < len(self.trials):
            trial = self.trials[k]
            if s.start == "manual":
                if not self._wait_for_go("waiting", ""):
                    return
                cue = clock.now() + 0.6                 # enough time for the screen to receive the plan
            else:
                cue = max(t + trial.rest_s, clock.now() + 0.6)
            self.state, self.until = "rest", cue
            if t > clock.now() + 0.1 and k == 0 and s.start != "manual":
                self._show("rest", "", t)
                if not self._sleep(t):
                    return
            self._show("cue", trial.task, cue, trial.number)
            if not self._sleep(cue):
                return
            self.at, self._open = k, True
            self.state, self.until = "cue", cue + s.cue_s
            self.rig.mark("cue", cue, "trial", trial.number, trial.task)
            end = cue + s.cue_s
            self._show("rest", "", end)
            if not self._sleep(end):
                return
            self.rig.mark("trial_end", end, "trial", trial.number, trial.task)
            self._open = False
            t, k = end, k + 1
            if k < len(self.trials) and self._pause:
                if not self._wait_for_go("paused", "Pause"):
                    return
                t = clock.now() + 1.0
                self._show("rest", "", clock.now())
            elif k < len(self.trials) and s.break_every and k % s.break_every == 0:
                if not self._wait_for_go("break", "Break"):
                    return
                t = clock.now() + 1.0
                self._show("rest", "", clock.now())
        self.state, self.until = "finished", 0.0
        self._show("end", "Thank you!", clock.now() + 0.5)

    def status(self) -> dict:
        """For the screen of the experimenter."""
        with self._lock:
            now = self.trials[self.at] if self.at >= 0 else None
            coming = self.trials[self.at + 1] if self.at + 1 < len(self.trials) else None
            return {"state": self.state, "trial": now.number if now else 0, "task": now.task if now else "",
                    "next": coming.task if coming else "", "total": self.trials[-1].number, "bad": sorted(self.bad),
                    "left_s": max(0.0, self.until - clock.now()) if self.until else 0.0, "pausing": self._pause}


def trials_table(events: pd.DataFrame) -> pd.DataFrame:
    """One row per trial from the events of a recording.

    start_s is the moment the cue was really on the participant screen; without that screen it is the planned moment.
    """
    kinds = {"trial": int, "task": object, "start_s": float, "end_s": float, "planned_s": float, "shown_s": float, "ok": bool}
    rows: list[list] = []
    if events.empty or "kind" not in events:
        return pd.DataFrame(rows, columns=list(kinds)).astype(kinds)
    e = events[(events["kind"] == "trial") & (events["trial"].astype(str) != "")].copy()
    e["trial"] = e["trial"].astype(int)
    for number, part in e.groupby("trial", sort=True):
        time_of = lambda label: next(iter(part.loc[part["label"] == label, "time_s"].astype(float)), np.nan)
        planned, shown, end = time_of("cue"), time_of("cue_shown"), time_of("trial_end")
        if np.isnan(planned):
            continue
        rows.append([number, part["task"].iloc[0], planned if np.isnan(shown) else shown, end, planned, shown,
                     bool("bad" not in set(part["label"]) and not np.isnan(end))])
    return pd.DataFrame(rows, columns=list(kinds)).astype(kinds)
