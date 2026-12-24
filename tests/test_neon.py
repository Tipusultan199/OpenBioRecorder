"""The Neon glasses: the real Pupil Labs library against a stand-in for the phone."""
import importlib.util
import tempfile
import time
import unittest
import warnings

import numpy as np

from openbiorecorder import Rig, Study, load
from openbiorecorder.report import remarks
from openbiorecorder.sources.neon import NeonSource, unit_of
from tests.fake_neon import SCALE, FakePhone
from tests.helpers import until

INSTALLED = importlib.util.find_spec("pupil_labs") is not None and importlib.util.find_spec("aiohttp") is not None


class Glasses(unittest.TestCase):
    """Starts a stand-in phone and a rig that uses it."""

    def begin(self, **settings):
        warnings.simplefilter("ignore", ResourceWarning)        # sockets that the RTSP library leaves open
        self.phone = FakePhone(**settings)
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(lambda: self.phone.close())
        study = Study.from_dict({
            "eye": {"use": True, "device": "neon", "address": f"127.0.0.1:{self.phone.port}", "record_on_phone": True},
            "recording": {"folder": self.folder.name, "lsl_markers": False}})
        self.rig = Rig(study)
        self.addCleanup(self.rig.close)
        self.rig.connect()
        return self.rig

    def eye(self) -> dict:
        return self.rig.status()["sensors"]["eye"]

    def errors(self, session, stream: str, channel: str) -> np.ndarray:
        """Time in the recording minus true time, in milliseconds."""
        table = session[stream].dropna(subset=[channel])
        true = table[channel].to_numpy() / SCALE + self.phone.begin - session.start_host
        return 1000.0 * (table["time_s"].to_numpy() - true)


@unittest.skipUnless(INSTALLED, "the Pupil Labs library is not installed")
class Recording(Glasses):
    def test_three_streams_with_true_times(self):
        rig = self.begin()
        self.assertTrue(rig.wait_ready(15))
        self.assertTrue(until(lambda: "imu" in rig.feeds and "eye_events" in rig.feeds))
        rig.start("P1")
        time.sleep(2.5)
        marked = rig.mark("hello")
        time.sleep(2.5)
        session = load(rig.stop())
        self.assertEqual(set(session.streams), {"gaze", "imu", "eye_events"})
        self.assertLess(np.abs(self.errors(session, "gaze", "x")).max(), 1.5)
        self.assertLess(np.abs(self.errors(session, "eye_events", "mean_gaze_x")).max(), 1.5)
        self.assertLess(np.abs(np.median(self.errors(session, "imu", "gyro_x"))), 4.0)     # the stamps are 22 ms ahead
        self.assertLess(session.streams["imu"].timing.moved_ms, -16.0)
        self.assertEqual(session.streams["gaze"].spec.rate, 200.0)
        blinks = session["eye_events"].query("event == 4")
        np.testing.assert_allclose(blinks["end_s"] - blinks["start_s"], 0.2, atol=1e-4)
        np.testing.assert_allclose(blinks["end_s"], blinks["time_s"], atol=1e-4)
        self.assertTrue(until(lambda: len(self.phone.requests) >= 3, 5))
        paths = [path for path, _ in self.phone.requests]
        self.assertEqual((paths[0], paths[-1]), ("/api/recording:start", "/api/recording:stop_and_save"))
        stamp = next(body["timestamp"] for path, body in self.phone.requests if body.get("name") == "hello")
        self.assertAlmostEqual(stamp / 1e9, self.phone.clock(marked), delta=0.002)


@unittest.skipUnless(INSTALLED, "the Pupil Labs library is not installed")
class MotionClock(Glasses):
    def test_motion_clock_that_is_29_hours_behind(self):
        rig = self.begin(imu_clock_s=-104543.2)
        self.assertTrue(rig.wait_ready(15))
        self.assertTrue(until(lambda: "imu" in rig.feeds))
        rig.start("P1")
        time.sleep(3.0)
        session = load(rig.stop())
        self.assertGreater(len(session["imu"]), 200)
        self.assertLess(np.abs(np.median(self.errors(session, "imu", "gyro_x"))), 8.0)
        self.assertTrue(any("Head motion: the time stamps" in r["text"] for r in remarks(session)))


@unittest.skipUnless(INSTALLED, "the Pupil Labs library is not installed")
class Problems(Glasses):
    def test_motion_sensor_that_hangs_does_not_stop_the_gaze(self):
        rig = self.begin(imu_empty=True)
        self.assertTrue(rig.wait_ready(15))
        self.assertTrue(until(lambda: "Unplug the glasses" in self.eye()["warning"]))
        self.assertEqual(self.eye()["state"], "on")
        self.phone.imu_empty = False
        self.assertTrue(until(lambda: self.eye()["warning"] == "" and "imu" in rig.feeds))

    def test_glasses_that_are_not_plugged_in(self):
        self.begin()
        self.phone.plugged_in = False
        self.rig.connect()
        self.assertTrue(until(lambda: "not connected to it" in self.eye()["message"]))
        self.phone.plugged_in = True
        self.assertTrue(self.rig.wait_ready(15))


@unittest.skipUnless(INSTALLED, "the Pupil Labs library is not installed")
class LostPhone(Glasses):
    def test_phone_that_leaves_and_comes_back_during_a_recording(self):
        rig = self.begin()
        self.assertTrue(rig.wait_ready(15))
        rig.start("P1")
        time.sleep(1.5)
        old = self.phone
        old.close()
        self.assertTrue(until(lambda: "does not answer" in self.eye()["message"], 15), self.eye()["message"])
        self.phone = FakePhone()
        rig.study.eye.address = f"127.0.0.1:{self.phone.port}"
        self.phone.begin = old.begin                    # the same true time in the data
        self.assertTrue(until(lambda: rig.sending("eye"), 15))
        time.sleep(1.5)
        session = load(rig.stop())
        timing = session.streams["gaze"].timing
        self.assertGreater(max((g.seconds for g in timing.gaps), default=0.0), 3.0, timing)
        self.assertLess(np.abs(self.errors(session, "gaze", "x")).max(), 3.0)


class Small(unittest.TestCase):
    def test_units(self):
        self.assertEqual([unit_of(n) for n in ("x", "worn", "pupil_diameter_left", "optical_axis_left_x", "eyelid_angle_top_left",
                                               "eyelid_aperture_right", "eyeball_center_left_z", "mono_left_x")],
                         ["px", "", "mm", "", "rad", "mm", "mm", "px"])

    def test_rate_is_measured_once(self):
        source = NeonSource(None, "eye", Study().eye)
        rng = np.random.default_rng(0)
        gaze = np.arange(80) * 0.005
        self.assertEqual(source.measured_rate("gaze", gaze[rng.random(80) > 0.15]), 200.0)
        motion = np.cumsum(np.tile([8.0, 8.0, 8.0, 8.0, 10.67, 10.67, 10.67], 10)) / 1000
        first = source.measured_rate("imu", motion)
        self.assertAlmostEqual(first, 104.0, delta=5)
        self.assertEqual(source.measured_rate("imu", motion * 1.02), first)



if __name__ == "__main__":
    unittest.main()
