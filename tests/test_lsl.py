"""Sensors over the Lab Streaming Layer: the real LSL library, with the sender in a process of its own."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from openbiorecorder import Rig, Study, load
from openbiorecorder.sources.lsl import fits, make_spec, program_of, read_description
from tests.helpers import until

INSTALLED = importlib.util.find_spec("pylsl") is not None
SENDER = Path(__file__).with_name("lsl_sender.py")


@unittest.skipUnless(INSTALLED, "pylsl is not installed")
class LslTest(unittest.TestCase):
    def send(self, *kinds) -> float:
        """Starts the sender. Returns the moment of its first sample."""
        self.sender = subprocess.Popen([sys.executable, "-B", str(SENDER), *kinds], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.stop, self.sender)
        return json.loads(self.sender.stdout.readline())["begin"]

    @staticmethod
    def stop(sender) -> None:
        if not sender.stdin.closed:
            sender.stdin.close()
        sender.wait(5)
        sender.stdout.close()

    def use(self, markers=False, **sensors) -> Rig:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.rig = Rig(Study.from_dict({**{slot: {"use": True, "device": "lsl", **s} for slot, s in sensors.items()},
                                        "recording": {"folder": folder.name, "lsl_markers": markers}}))
        self.addCleanup(self.rig.close)
        self.rig.connect()
        return self.rig

    def message(self, slot: str) -> str:
        return self.rig.sources[slot].message


class ThreeStreams(LslTest):
    def test_values_and_times_are_right(self):
        begin = self.send("eeg", "emg", "gaze", "markers")
        rig = self.use(markers=True, eeg={}, emg={}, eye={"device": "lsl"})
        self.assertTrue(rig.wait_ready(20), rig.status()["log"])
        rig.start("P1")
        time.sleep(8.0)
        session = load(rig.stop())
        since = session.start_host - begin                  # recording time + since = time of the sender

        eeg, table = session.stream("eeg"), session["eeg"]
        self.assertEqual((eeg.spec.channels, eeg.units, eeg.spec.rate), (["Fz", "Cz"], ["µV", "µV"], 500.0))
        self.assertEqual((eeg.spec.device["program"], eeg.timing.method, eeg.timing.lost), ("NIC2", "follow", 0))
        error = 1000.0 * (table["time_s"] + since - table["Fz"] / 10.0)
        self.assertLess(np.ptp(error), 3.0)                 # even, and later by the constant delay of the link
        self.assertTrue(5.0 < error.median() < 14.0, error.median())

        emg = session.stream("emg")
        self.assertEqual((emg.spec.channels, emg.units), (["RAW 1", "RAW 2"], ["mV", "mV"]))
        self.assertEqual((emg.spec.device["program"], emg.timing.method), ("OpenSignals", "grid"))
        number = (emg.rows["counter"].to_numpy() - 65000) % 65536
        self.assertEqual(set(range(int(number[0]), int(number[-1]))) - set(number.astype(int)),
                         {n for n in [*range(1200, 1230), 2500] if number[0] < n < number[-1]})
        self.assertEqual(emg.timing.lost, sum(number[0] < n < number[-1] for n in [*range(1200, 1230), 2500]))
        counts = 32768 + np.round(8000 * np.sin(number / 50.0))
        np.testing.assert_allclose(emg.values[:, 0], (counts / 65536 - 0.5) * 3.0, atol=1e-9)
        error = 1000.0 * (emg.times + since - number / (1000.0 * (1 + 90e-6)))
        self.assertLess(np.ptp(error), 4.0)
        self.assertTrue(8.0 < np.median(error) < 20.0, np.median(error))

        table = session["gaze"]
        error = 1000.0 * (table["time_s"] + since - table["x"] / 10.0)
        self.assertEqual(session.stream("gaze").timing.method, "stamps")
        self.assertLess(np.abs(error).max(), 1.0)           # these time stamps are true, so the times are exact
        np.testing.assert_allclose(table["y"], table["x"] / 30.0, rtol=1e-12)       # 64-bit numbers stay exact

        marks = session.events[session.events["kind"] == "lsl"]
        self.assertGreater(len(marks), 10)
        true = marks["label"].str.removeprefix("at ").astype(float)
        self.assertLess(np.abs(marks["time_s"].astype(float) + since - true).max(), 0.001)
        self.assertEqual(set(marks["detail"]), {"Test Markers"})


class Connection(LslTest):
    def test_a_sender_that_stops_and_returns(self):
        self.send("eeg")
        rig = self.use(eeg={"channels": ["A", "B", "C"]})
        self.assertTrue(rig.wait_ready(20))
        self.assertIn("name 3 channels, but the device sends 2", rig.sources["eeg"].warning)
        rig.start("P1")
        time.sleep(1.5)
        self.stop(self.sender)
        self.assertTrue(until(lambda: not rig.sending("eeg")))
        self.assertTrue(until(lambda: "Looking for an EEG stream" in self.message("eeg")
                              or "has stopped" in self.message("eeg")), self.message("eeg"))
        self.send("eeg")
        self.assertTrue(until(lambda: rig.sending("eeg"), 20), self.message("eeg"))
        time.sleep(1.5)
        session = load(rig.stop())
        eeg = session.stream("eeg")
        self.assertEqual(list(session.streams), ["eeg"])
        self.assertEqual(len(eeg.timing.gaps), 1)
        self.assertGreater(eeg.timing.gaps[0].seconds, 1.0)
        self.assertTrue((np.diff(eeg.times) > 0).all())
        texts = " ".join(session.events["label"])
        self.assertIn("EEG: ", texts)

    def test_chosen_stream(self):
        self.send("emg", "eeg")
        self.use(eeg={"stream": "Other"}, emg={"stream": "opensignals"})
        self.assertTrue(until(lambda: self.rig.sending("emg")))
        self.assertTrue(until(lambda: "'Test NIC2'" in self.message("eeg")))
        self.assertIn("Looking for the LSL stream 'Other'", self.message("eeg"))


class Markers(LslTest):
    def test_no_marker_is_missed(self):
        """Markers right after the start, from a program that ends, and from the same program started again."""
        begin = self.send("eeg", "markers", "last")
        rig = self.use(markers=True, eeg={})
        self.assertTrue(until(lambda: rig.status()["marker_programs"] == ["Test Markers"]))
        self.assertTrue(rig.wait_ready(20))
        self.assertTrue(until(lambda: any(kind == "lsl" for _, kind, _, _ in rig.recent)))
        rig.start("P1")
        time.sleep(2.2)
        self.sender.stdin.close()
        last = json.loads(self.sender.stdout.readline())["last"]
        since = rig.started - begin
        again = self.send("eeg", "markers")
        time.sleep(4.0)
        session = load(rig.stop())
        marks = session.events[session.events["kind"] == "lsl"]
        at, sent = marks["time_s"].astype(float).to_numpy(), marks["label"].str.removeprefix("at ").astype(float).to_numpy()
        first = np.abs(at + since - sent) < 0.002                       # markers of the first program
        second = np.abs(at + session.start_host - again - sent) < 0.002
        self.assertTrue((first ^ second).all(), marks)                  # every marker has its true time, none comes twice
        self.assertTrue(np.isclose(sent[first], last, atol=1e-5).any(), "the last marker of the first program")
        self.assertLess(at[0], 0.6)                                     # one marker every half second from the start
        self.assertLess(np.diff(at[first]).max(), 0.75)
        self.assertGreater(second.sum(), 2)
        self.assertEqual(len(set(marks["label"])), len(marks))


class Descriptions(unittest.TestCase):
    """What the program learns from the description of a stream."""

    def description(self, name="X", kind="EEG", count=2, form="float32", desc="", rate=500, source="s") -> dict:
        return read_description(f"<info><name>{name}</name><type>{kind}</type><channel_count>{count}</channel_count>"
                                f"<channel_format>{form}</channel_format><source_id>{source}</source_id><nominal_srate>{rate}"
                                f"</nominal_srate><hostname>pc</hostname><desc>{desc}</desc></info>")

    def test_programs(self):
        maker = "<manufacturer>NeuroElectrics</manufacturer>"
        self.assertEqual(program_of(self.description(desc=maker)), "NIC2")
        self.assertEqual(program_of(self.description(name="OpenSignals", kind="00:07:80:00:00:00")), "OpenSignals")
        self.assertEqual(program_of(self.description(name="BrainVision RDA")), "")
        self.assertEqual(program_of(self.description(name="Mechanic")), "")

    def test_which_sensor(self):
        self.assertTrue(fits(self.description(kind="EEG"), "eeg"))
        self.assertFalse(fits(self.description(kind="Quality"), "eeg"))
        self.assertTrue(fits(self.description(name="OpenSignals", kind="00:07:80:00:00:00"), "emg"))
        self.assertTrue(fits(self.description(name="Neon Companion_Neon Gaze", kind="Gaze"), "eye"))
        self.assertFalse(fits(self.description(name="Neon Companion_Neon Events", kind="Event", form="string"), "eye"))
        self.assertFalse(fits(self.description(kind="Markers", form="string"), "eeg"))

    def test_channels(self):
        channel = lambda label, unit: f"<channel><label>{label}</label><unit>{unit}</unit></channel>"
        d = self.description(name="OpenSignals", kind="x", count=3, rate=1000, form="double64", desc="<channels>"
                             + channel("nSeq", "") + channel("RAW", "") + channel("RAW", "") + "</channels>")
        spec, counter, _ = make_spec(d, "emg", [])
        self.assertEqual((counter, spec.channels, spec.counter, spec.timing, spec.digits), (0, ["RAW 1", "RAW 2"], True, "grid", 17))
        spec, _, remark = make_spec(d, "emg", ["Flexor", "Extensor"])
        self.assertEqual((spec.channels, remark), (["Flexor", "Extensor"], ""))
        spec, counter, remark = make_spec(self.description(count=2), "eeg", ["Only one"])
        self.assertEqual((counter, spec.channels, spec.timing, spec.digits), (None, ["Ch1", "Ch2"], "auto", 9))
        self.assertIn("name 1 channels", remark)


if __name__ == "__main__":
    unittest.main()
