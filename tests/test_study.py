"""Study files, the trial runner, the sync test and the signal checks."""
import dataclasses
import time
import types
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from openbiorecorder import clock, quality
from openbiorecorder.stream import LiveClock, Ring, StreamSpec
from openbiorecorder.study import (CONVERSIONS, DEVICES, EXPORTS, ORDERS, SLOTS, STARTS, TIMINGS, Recording, Sensor, Study, StudyError,
                           Trials, to_toml, tomllib)
from openbiorecorder.synctest import describe, find_taps, measure
from openbiorecorder.trials import TrialRunner, make_schedule, trials_table
from tests.helpers import FolderTest, build, spec, until

ROOT = Path(__file__).parents[1]


class StudyFile(FolderTest):
    def test_round_trip(self):
        study = Study.from_dict({
            "name": 'Reach "and" grasp \\ ü\n2', "markers": ["a", "b, c"],
            "eeg": {"use": True, "device": "brainflow", "board": "CYTON_BOARD", "address": "COM3", "channels": ["Fz", "Cz"],
                    "latency_ms": 31.5},
            "trials": {"use": True, "tasks": ["One", "Two"], "repeats": 7, "sound": False}})
        study.save(self.folder / "deep" / "study.toml")
        self.assertEqual(Study.load(self.folder / "deep" / "study.toml"), study)
        self.assertEqual(tomllib.loads(to_toml(study.to_dict())), study.to_dict())
        self.assertEqual(study.used, ["eeg"])

    def test_short_file_with_a_byte_order_mark(self):
        path = self.folder / "s.toml"
        path.write_bytes('\ufeffname = "Short"\n[emg]\nuse = true\nlatency_ms = 40\n'.encode("utf-8"))      # Windows Notepad
        study = Study.load(path)
        self.assertEqual((study.name, study.used, study.emg.latency_ms, study.emg.device), ("Short", ["emg"], 40.0, "lsl"))

    def test_mistakes_are_explained(self):
        for data, text in (
                ({"eeg": {"devise": "lsl"}}, r"no setting 'eeg.devise'. Did you mean 'device'\?"),
                ({"eeg": {"device": "neon"}}, "EEG: device must be one of lsl, brainflow, simulated, not 'neon'"),
                ({"eeg": {"use": "yes"}}, "eeg.use must be true or false"), ({"eeg": 5}, "eeg must be a table"),
                ({"trials": {"repeats": 2.5}}, "trials.repeats must be a whole number"),
                ({"trials": {"repeats": 0}}, "Trials: repeats must be between 1 and 10000"),
                ({"trials": {"cue_s": float("nan")}}, "Trials: cue_s must be between"),
                ({"trials": {"use": True, "tasks": [" "]}}, "name at least one task"),
                ({"eye": {"channels": "x"}}, "eye.channels must be a list"), ({"name": " "}, "needs a name"),
                ({"markers": [str(k) for k in range(10)]}, "at most 9"),
                ({"recording": {"exports": ["pdf"]}}, "Recording: exports must be one of csv")):
            with self.assertRaisesRegex(StudyError, text):
                Study.from_dict(data)
        with self.assertRaisesRegex(StudyError, "There is no file"):
            Study.load(self.folder / "none.toml")
        (self.folder / "bad.toml").write_text("name = ", encoding="utf-8")
        with self.assertRaisesRegex(StudyError, "not a valid TOML file"):
            Study.load(self.folder / "bad.toml")


class Documentation(unittest.TestCase):
    """The examples can be opened, and docs/study_file.md explains every setting."""

    def test_examples(self):
        files = sorted((ROOT / "examples" / "studies").glob("*.toml"))
        self.assertGreaterEqual(len(files), 7)
        for file in files:
            with self.subTest(file=file.name):
                self.assertTrue(Study.load(file).used)

    def test_every_setting_is_explained(self):
        text = (ROOT / "docs" / "study_file.md").read_text(encoding="utf-8")
        for kind in (Study, Sensor, Trials, Recording):
            for setting in dataclasses.fields(kind):
                self.assertIn(f"`{setting.name}`" if setting.name not in ("eeg", "emg", "eye", "trials", "recording")
                              else f"`[{setting.name}]`", text)
        for values in (*DEVICES.values(), TIMINGS, CONVERSIONS, ORDERS, STARTS, EXPORTS):
            for value in values:
                self.assertIn(f'`"{value}"`', text)


class Schedule(unittest.TestCase):
    def tasks(self, seed=0, **settings) -> list[str]:
        return [t.task for t in make_schedule(Trials(**settings), np.random.default_rng(seed))]

    def test_orders(self):
        self.assertEqual(self.tasks(tasks=["A", "B"], repeats=2, order="listed"), ["A", "B", "A", "B"])
        self.assertEqual(self.tasks(tasks=["A", "B"], repeats=2, order="blocks"), ["A", "A", "B", "B"])
        for seed in range(30):
            names = self.tasks(seed, tasks=["A", "B", "C"], repeats=10)
            self.assertEqual([names.count(x) for x in "ABC"], [10, 10, 10])
            self.assertTrue(all(sorted(names[k:k + 3]) == ["A", "B", "C"] for k in range(0, 30, 3)))
            self.assertTrue(all(a != b for a, b in zip(names[:-1], names[1:])))
        self.assertEqual(self.tasks(tasks=["A"], repeats=3), ["A", "A", "A"])

    def test_rests(self):
        rests = [t.rest_s for t in make_schedule(Trials(repeats=200, rest_s=2.0, rest_extra_s=0.5), np.random.default_rng(0))]
        self.assertTrue(2.0 <= min(rests) < 2.01 and 2.49 < max(rests) <= 2.5)


class FakeRig:
    """Collects the events that the trial runner makes."""

    def __init__(self):
        self.rows = []

    def event(self, t, kind, label, trial="", task="", detail=""):
        self.rows.append([t, t, kind, label, trial, task, detail])

    mark = lambda self, label, t, kind, trial, task: self.event(t, kind, label, trial, task)
    note = lambda self, *text: self.rows.append(text)

    def table(self):
        return trials_table(pd.DataFrame(self.rows, columns=["t_host", "time_s", "kind", "label", "trial", "task", "detail"]))


class Runner(unittest.TestCase):
    def test_numbers_go_on(self):
        """Trials that are started again in the same recording get new numbers."""
        settings = Trials(tasks=["A", "B"], repeats=2)
        runner = TrialRunner(FakeRig(), settings, seed=1, first=5)
        self.assertEqual([t.number for t in runner.trials], [5, 6, 7, 8])
        self.assertEqual((runner.next_number, runner.status()["total"]), (5, 8))
        runner.at = 1
        runner.repeat()
        self.assertEqual((runner.next_number, runner.trials[-1].number, runner.bad), (7, 9, {6}))

    def run_trials(self, **settings) -> tuple[FakeRig, TrialRunner]:
        rig = FakeRig()
        settings = {"tasks": ["A", "B"], "repeats": 1, "first_rest_s": 0.0, "rest_s": 0.1, "rest_extra_s": 0.0, "cue_s": 0.3, **settings}
        runner = TrialRunner(rig, Trials(use=True, **settings), seed=1)
        runner.start()
        self.addCleanup(runner.stop)
        return rig, runner

    def test_cues_come_when_they_were_planned(self):
        rig, runner = self.run_trials(repeats=2)
        shown = set()
        end = time.monotonic() + 8
        while runner.state != "finished" and time.monotonic() < end:
            for item in runner.screen():                    # the participant screen: shows a cue 3 ms late and reports it
                if item["kind"] == "cue" and item["id"] not in shown and clock.now() > item["at"]:
                    shown.add(item["id"])
                    runner.shown(item["id"], item["at"] + 0.003)
                    runner.shown(item["id"], item["at"] + 9.0)          # a second report changes nothing
            time.sleep(0.002)
        table = rig.table()
        self.assertEqual((len(table), table["ok"].all(), len(runner.screen()) > 0), (4, True, True))
        np.testing.assert_allclose(table["shown_s"] - table["planned_s"], 0.003, atol=1e-6)
        np.testing.assert_allclose(table["start_s"], table["shown_s"])
        np.testing.assert_allclose(table["end_s"] - table["planned_s"], 0.3, atol=1e-6)
        self.assertGreaterEqual(np.diff(table["planned_s"]).min(), 0.6 - 1e-6)          # time for the screen to receive the plan

    def test_repeat_pause_and_stop(self):
        rig, runner = self.run_trials(start="manual", tasks=["A"], repeats=2)
        self.assertTrue(until(lambda: runner.state == "waiting"))
        runner.repeat()                                                                  # nothing to repeat yet
        runner.go()
        self.assertTrue(until(lambda: runner.state == "cue"))
        runner.repeat()
        runner.repeat()
        self.assertEqual((runner.status()["total"], runner.status()["bad"]), (3, [1]))
        self.assertTrue(until(lambda: runner.state == "waiting"))
        runner.go()
        self.assertTrue(until(lambda: runner.state == "cue"))
        runner.stop()
        self.assertEqual(runner.state, "stopped")
        table = rig.table()
        self.assertEqual(table["ok"].tolist(), [False, False])                          # marked as bad, and stopped in the middle

    def test_breaks(self):
        _, runner = self.run_trials(break_every=1)
        self.assertTrue(until(lambda: runner.state == "break"))
        runner.go()
        self.assertTrue(until(lambda: runner.state == "finished", 6))

    def test_table_without_trials(self):
        table = trials_table(pd.DataFrame())
        self.assertEqual((len(table), str(table["ok"].dtype), len(table[table["ok"]])), (0, "bool", 0))


class SyncTest(FolderTest):
    def recording(self, taps, eeg_ms=32.0, emg_ms=45.0, set_ms=0.0, imu=True, noise=1.0):
        rng = np.random.default_rng(0)

        def knock(t, late_ms):
            out = np.zeros(len(t))
            for at in taps:
                after = np.maximum(t - at - late_ms / 1000, 0)
                out += (after > 0) * np.exp(-after / 0.02) * np.cos(2 * np.pi * 35 * after)
            return out
        streams = []
        for name, kind, rate, late, size, usual in (("eeg", "EEG", 500, eeg_ms, 180, 8), ("emg", "EMG", 1000, emg_ms, 0.7, 0.006),
                                                    ("imu", "IMU", 100, 0.0, 0.8, 0.004)):
            if name == "imu" and not imu:
                continue
            t = np.arange(0, 25, 1 / rate)
            v = knock(t, late)[:, None] * size + noise * rng.normal(0, usual, (len(t), 2))
            channels = ["acc_x", "acc_y"] if name == "imu" else ["a", "b"]
            streams.append((spec(name, kind, channels, rate, latency_ms=0.0 if name == "imu" else set_ms), t, v))
        return build(self.folder / f"{len(list(self.folder.iterdir()))}", streams, seconds=25.0)

    def test_delays(self):
        taps = 2.0 + np.cumsum(0.9 + 0.3 * np.random.default_rng(1).random(16))
        result = measure(self.recording(taps))
        self.assertTrue(result.ok, result.problem)
        self.assertEqual((result.reference, result.taps), ("imu", 16))
        delays = {d.stream: d for d in result.delays}
        self.assertAlmostEqual(delays["eeg"].latency_ms, 32.0, delta=5.0)
        self.assertAlmostEqual(delays["emg"].latency_ms, 45.0, delta=5.0)
        self.assertAlmostEqual(delays["emg"].delay_ms - delays["eeg"].delay_ms, 13.0, delta=3.0)
        self.assertIn("EMG arrives 4", describe(result))
        again = {d.stream: d for d in measure(self.recording(taps, set_ms=30.0)).delays}        # a delay is set already
        self.assertAlmostEqual(again["eeg"].latency_ms, 32.0, delta=5.0)
        self.assertAlmostEqual(again["eeg"].delay_ms, 2.0, delta=5.0)

    def test_two_amplifiers_without_glasses(self):
        taps = 2.0 + np.cumsum(0.9 + 0.3 * np.random.default_rng(2).random(16))
        result = measure(self.recording(taps, imu=False))
        self.assertEqual((result.reference, len(result.delays)), ("eeg", 1))
        self.assertAlmostEqual(result.delays[0].delay_ms, 13.0, delta=3.0)

    def test_nothing_to_find(self):
        self.assertIn("taps were found in IMU", measure(self.recording([3.0, 4.0])).problem)
        self.assertIn("at least two sensors", measure(build(self.folder / "one", [
            (spec("eeg", "EEG", ["a"], 500), np.arange(5000) / 500, np.random.default_rng(0).normal(size=5000))])).problem)
        self.assertEqual(len(find_taps(np.arange(1000) / 500, np.zeros((1000, 2)))), 0)


class Checks(unittest.TestCase):
    """The remarks about running signals."""

    def remarks(self, modality, values, rate=500.0, unit="µV", channels=None):
        values = np.asarray(values, float).reshape(len(values), -1)
        channels = channels or [f"c{k}" for k in range(values.shape[1])]
        slot = {"EEG": "eeg", "EMG": "emg"}.get(modality, "eye")
        ring = Ring(values.shape[1], len(values))
        now = clock.now()
        ring.add(now - np.arange(len(values))[::-1] / rate, values)
        feed = types.SimpleNamespace(spec=StreamSpec(slot, modality, "x", channels, [unit] * len(channels), rate), slot=slot, ring=ring,
                                     last_arrival=now, count=len(values), rate_now=lambda s: rate, rig=types.SimpleNamespace(study=Study()))
        return " ".join(r["text"] for r in quality.check(feed))

    def test_eeg(self):
        rng = np.random.default_rng(0)
        t = np.arange(2500) / 500
        fine = rng.normal(0, 10, (2500, 4))
        self.assertEqual(self.remarks("EEG", fine), "Signal OK")
        self.assertIn("No signal in c1.", self.remarks("EEG", fine * [1, 0, 1, 1] + 5))
        hum = 80 * np.sin(2 * np.pi * 60 * t)[:, None] * [0, 0, 1, 0]
        self.assertIn("Strong mains hum in c2.", self.remarks("EEG", fine + hum))
        self.assertIn("Strong mains hum in c2.", self.remarks("EEG", (fine + hum) / 1000, unit="mV"))
        self.assertIn("All channels show the same signal", self.remarks("EEG", fine[:, :1] * [1, 1, 1, 1] * 5))
        self.assertIn("Very large signal in c0", self.remarks("EEG", fine + np.sin(2 * np.pi * 2 * t)[:, None] * [900, 0, 0, 0]))
        self.assertIn("Signal OK", self.remarks("EEG", fine + 40000))           # a large constant part is usual

    def test_glasses(self):
        gaze = np.column_stack([np.random.default_rng(0).normal(800, 50, 1000), np.random.default_rng(1).normal(600, 50, 1000),
                                np.ones(1000)])
        self.assertEqual(self.remarks("GAZE", gaze, 200, channels=["x", "y", "worn"]), "Signal OK")
        self.assertIn("not worn", self.remarks("GAZE", gaze * [1, 1, 0], 200, channels=["x", "y", "worn"]))
        self.assertIn("does not move", self.remarks("GAZE", gaze * 0 + 1, 200, channels=["x", "y", "worn"]))


class Live(unittest.TestCase):
    """The simple clock for the screen."""

    def test_a_stall_and_a_loss(self):
        for lost, expected in ((0, 0.0), (1000, 1000 / 500)):
            live, t, out = LiveClock(500.0, stamps=False), 50.0, []
            for k in range(1500):                                               # 10 samples every 20 ms
                t = 50.0 + 0.02 * k
                if 600 <= k < 625:                                              # nothing for half a second, then everything
                    continue
                n = 260 if k == 625 else 10
                shift = lost / 500 if k > 625 else 0.0
                out.append(live.times(np.zeros(n), np.full(n, t + shift + 0.01)))
            self.assertAlmostEqual(out[-1][-1] - out[0][-1], 0.02 * 1499 + expected, delta=0.02)

    def test_ring(self):
        ring = Ring(1, 100)
        for k in range(25):
            ring.add(np.arange(10 * k, 10 * k + 10, dtype=float), np.arange(10 * k, 10 * k + 10)[:, None])
        t, v = ring.last(50.0)
        np.testing.assert_array_equal(t, np.arange(200, 250))
        np.testing.assert_array_equal(v[:, 0], t)
        ring.add(np.arange(1000.0, 1500.0), np.zeros((500, 1)))                 # more than fits
        self.assertEqual(len(ring.last(1e9)[0]), 100)


class Names(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(SLOTS, ("eeg", "emg", "eye"))
        one = StreamSpec("eeg", "wrong", "x", ["a", "A", "b;c", "  "], ["uV"])
        self.assertEqual((one.modality, one.channels, one.units), ("OTHER", ["a", "A_2", "b c", "Ch4"], ["uV", "", "", ""]))
        self.assertEqual(StreamSpec.from_dict({**one.to_dict(), "from_a_later_version": 1}), one)


if __name__ == "__main__":
    unittest.main()
