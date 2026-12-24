"""The rig with simulated sensors: every combination of one, two and three sensors, and what can go wrong."""
import itertools
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest import mock

import numpy as np

from openbiorecorder import Rig, Study, clock, load, recorder
from openbiorecorder.export import export
from openbiorecorder.recorder import write_json
from openbiorecorder.report import remarks, write_report
from openbiorecorder.sources.simulated import SimulatedSource
from openbiorecorder.study import SLOTS
from tests.helpers import FolderTest, spec, until

STREAMS = {"eeg": {"eeg"}, "emg": {"emg"}, "eye": {"gaze", "imu"}}


def study(folder, *slots, **more) -> Study:
    return Study.from_dict({**{slot: {"use": True, "device": "simulated"} for slot in slots},
                            "recording": {"folder": str(folder), "lsl_markers": False}, **more})


class Combinations(FolderTest):
    def test_one_two_or_three_sensors(self):
        """All seven combinations are recorded at the same time."""
        chosen = [c for n in (1, 2, 3) for c in itertools.combinations(SLOTS, n)]
        self.assertEqual(len(chosen), 7)

        def record(slots):
            with Rig(study(self.folder, *slots, name=" ".join(slots))) as rig:
                if not rig.wait_ready(20):
                    raise RuntimeError(f"{slots}: {rig.status()['log']}")
                rig.start("P1")
                time.sleep(2.0)
                rig.mark("here")
                time.sleep(0.3)
                return slots, rig.stop()

        with ThreadPoolExecutor(7) as pool:
            for slots, folder in pool.map(record, chosen):
                with self.subTest(sensors=slots):
                    session = load(folder)
                    names = set(session.streams) - {"eye_events"}
                    self.assertEqual(names, set().union(*(STREAMS[s] for s in slots)))
                    for name in names:
                        s = session.stream(name)
                        self.assertLess(s.times[0], 0.1)
                        self.assertGreater(s.times[-1], session.duration - 0.1)
                        if name in ("eeg", "emg"):
                            self.assertEqual(s.timing.lost, 0)
                            self.assertLess(abs(len(s.times) / s.spec.rate - session.duration), 0.01)
                    self.assertEqual(session.events.query("kind == 'marker'")["label"].tolist(), ["here"])
                    self.assertFalse([r for r in remarks(session) if r["level"] == "problem"])
                    write_report(session)
                    self.assertGreaterEqual(len(export(session, ["csv", "merged", "imotions", "xdf"])), 4)


class Recording(FolderTest):
    def rig(self, *slots, **more) -> Rig:
        rig = Rig(study(self.folder, *slots, **more))
        self.addCleanup(rig.close)
        return rig

    def push(self, feed, n=100, seconds=0.2, value=1.0):
        """New samples that end now."""
        now = clock.now()
        feed.push(now - np.linspace(seconds, 0, n), np.full((n, len(feed.spec.channels)), value), None, now)

    def test_wrong_order(self):
        rig = self.rig()
        with self.assertRaisesRegex(RuntimeError, "No sensor is connected"):
            rig.start("P1")
        rig.open("eeg", spec("eeg", "EEG", ["a"], 500))
        with self.assertRaisesRegex(RuntimeError, "No recording is running"):
            rig.stop()
        rig.start("P1")
        with self.assertRaisesRegex(RuntimeError, "already running"):
            rig.start("P1")
        rig.stop()
        self.assertFalse(rig.recording)

    def test_a_slow_disk_does_not_cost_the_first_samples(self):
        rig = self.rig("emg")
        rig.connect()
        self.assertTrue(rig.wait_ready(20))

        def slowly(path, data):
            time.sleep(0.4)
            write_json(path, data)
        with mock.patch.object(recorder, "write_json", slowly):
            rig.start("P1")
            time.sleep(1.0)
            session = load(rig.stop())
        self.assertLess(session.stream("emg").times[0], 0.01)
        self.assertAlmostEqual(session.duration, 1.0, delta=0.1)
        self.assertEqual(session.info["started"][:16], datetime.now().astimezone().isoformat()[:16])

    def test_folder_names(self):
        rig = self.rig(name="Study: A/B?")
        rig.open("eeg", spec("eeg", "EEG", ["a"], 500))
        folders = []
        for participant in ("../P 1", "../P 1", "", "CON"):
            folders.append(rig.start(participant))
            rig.stop()
        self.assertEqual([f.parent.name for f in folders], ["-P 1", "-P 1", "no participant", "CON_"])
        self.assertEqual({f.parent.parent for f in folders}, {self.folder / "Study- A-B-"})
        self.assertEqual(len(set(folders)), 4)                      # two in the same second get different folders
        self.assertEqual(load(folders[0]).info["participant"], "../P 1")

    def test_marker_times(self):
        rig = self.rig()
        rig.open("eeg", spec("eeg", "EEG", ["a"], 500))
        rig.start("P1")
        a = clock.now()
        rig.mark("now")
        b = clock.now()
        rig.mark("earlier", a - 0.25, detail="with, comma")
        session = load(rig.stop())
        events = session.events.set_index("label")
        self.assertTrue(a - 1e-6 <= float(events.loc["now", "t_host"]) <= b + 1e-6)
        self.assertAlmostEqual(float(events.loc["earlier", "t_host"]), a - 0.25, places=5)
        self.assertEqual(events.loc["earlier", "detail"], "with, comma")
        self.assertAlmostEqual(float(session.unix(float(events.loc["now", "time_s"]))), time.time(), delta=5)

    def test_a_device_that_comes_back_with_other_channels(self):
        rig = self.rig()
        self.push(rig.open("eeg", spec("eeg", "EEG", ["a", "b"], 500)))
        rig.start("P1")
        self.push(rig.open("eeg", spec("eeg", "EEG", ["a", "b"], 500)), value=1)           # the same device again
        self.push(rig.open("eeg", spec("eeg", "EEG", ["a", "b", "c"], 500)), value=2)      # one more electrode
        session = load(rig.stop())
        self.assertEqual(set(session.streams), {"eeg", "eeg_2"})
        self.assertEqual(session.stream("eeg_2").spec.channels, ["a", "b", "c"])
        self.assertEqual(set(session.stream("eeg_2").raw["c"]), {2.0})

    def test_a_connection_that_fails_does_not_disturb_the_others(self):
        real = SimulatedSource.connection
        broken = []

        def connection(source):
            if source.slot == "emg" and len(broken) < 2:
                broken.append(1)
                raise OSError("the cable is loose")
            real(source)
        with mock.patch.object(SimulatedSource, "connection", connection), mock.patch.object(SimulatedSource, "retry_s", 0.3):
            rig = self.rig("eeg", "emg")
            rig.connect()
            self.assertTrue(until(lambda: "the cable is loose" in rig.status()["sensors"]["emg"]["message"], 3))
            self.assertTrue(rig.wait_ready(10))
            self.assertEqual(rig.status()["sensors"]["emg"]["state"], "on")

    def test_a_sensor_is_disconnected_while_recording(self):
        rig = self.rig("eeg", "emg")
        rig.connect()
        self.assertTrue(rig.wait_ready(20))
        rig.start("P1")
        time.sleep(0.8)
        rig.disconnect("emg")
        time.sleep(2.6)
        session = load(rig.stop())
        self.assertGreater(session.stream("eeg").times[-1], session.duration - 0.1)
        self.assertLess(session.stream("emg").times[-1], 1.2)
        self.assertIn("EMG ends", " ".join(r["text"] for r in remarks(session)))


if __name__ == "__main__":
    unittest.main()
