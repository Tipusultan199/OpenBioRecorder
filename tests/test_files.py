"""Recordings on disk: every number survives, also after a crash and with a full disk. Exports and report."""
import errno
import importlib.util
import json
import unittest
from unittest import mock

import numpy as np
import pandas as pd

from openbiorecorder import clock, recorder
from openbiorecorder.export import export, head_angles, merged_table
from openbiorecorder.recorder import SessionWriter
from openbiorecorder.report import html, remarks, write_report
from openbiorecorder.session import SessionError, find_sessions, load
from openbiorecorder.units import are_counts, convert, plux_emg
from tests.helpers import START, FolderTest, build, spec, three_sensors, until


class Exact(FolderTest):
    def test_every_number_survives(self):
        rng = np.random.default_rng(0)
        t = np.arange(5000) / 1000.0
        small = rng.normal(0, 1, (5000, 3)).astype(np.float32) * np.array([1e-6, 1.0, 1e6], np.float32)
        large = rng.normal(0, 1, (5000, 3)) * np.array([1e-9, 1.0, 1e12])
        counter = np.arange(5000) + 7
        session = build(self.folder / "a", [(spec("eeg", "EEG", "abc", 1000), t, small),
                                            (spec("emg", "EMG", "abc", 1000, digits=17, counter=True), t, large, counter)])
        np.testing.assert_array_equal(session.stream("eeg").raw[["a", "b", "c"]].to_numpy(np.float32), small)
        np.testing.assert_array_equal(session.stream("emg").raw[["a", "b", "c"]].to_numpy(float), large)
        np.testing.assert_array_equal(session.stream("emg").raw["counter"], counter)
        np.testing.assert_allclose(session["eeg"]["time_s"], t, atol=1.1e-6)

    def test_unusual_names(self):
        name = 'P1 "x", <b>&amp;\nü 眼'
        session = build(self.folder / "a", [(spec("eeg", "EEG", ["a,b", 'q"', "a,b", ""], 100), np.arange(300) / 100, np.ones((300, 4)))],
                        [(1.0, "marker", 'say "hi", then\ngo; µ', "", "", "détail")], participant=name, note=name)
        self.assertEqual(session.stream("eeg").spec.channels, ["a b", "q", "a b_2", "Ch4"])
        self.assertEqual(session.events["label"].iloc[0], 'say "hi", then\ngo; µ')
        self.assertEqual(session.info["participant"], name)
        page = html(session)
        self.assertNotIn("<b>&amp;", page)
        self.assertIn("&lt;b&gt;&amp;amp;", page)
        export(session, ["csv", "merged", "xdf", "imotions"])


class Crash(FolderTest):
    def test_a_recording_that_was_cut_off(self):
        t = np.arange(4000) / 500.0
        session = build(self.folder / "a", [(spec("eeg", "EEG", ["Fz", "Cz"], 500), t, np.column_stack([t, -t]))],
                        [(1.0, "marker", "one"), (2.0, "marker", "two")], closed=False)
        for file, cut in (("streams/eeg.csv", 9), ("events.csv", 5)):          # in the middle of a line
            path = self.folder / "a" / file
            path.write_bytes(path.read_bytes()[:-cut])
        session = load(self.folder / "a")
        self.assertFalse(session.finished)
        self.assertEqual(len(session["eeg"]), 3999)
        np.testing.assert_allclose(session["eeg"]["Fz"], t[:-1])
        self.assertEqual(list(session.events["label"]), ["one"])
        self.assertAlmostEqual(session.duration, t[-2] + 0.005, places=4)
        self.assertIn("was not closed normally", remarks(session)[0]["text"])
        write_report(session)
        export(session, ["csv", "merged", "xdf"])

    def test_empty_files_and_wrong_folders(self):
        build(self.folder / "a", [(spec("eeg", "EEG", ["Fz"], 500), [], np.empty((0, 1)))])
        for file in ("streams/eeg.csv", "events.csv", "clock.csv"):
            (self.folder / "a" / file).write_bytes(b"")
        session = load(self.folder / "a" / "session.json")
        self.assertEqual(len(session["eeg"]), 0)
        self.assertIn("EEG: no data.", [r["text"] for r in remarks(session)])
        write_report(session)
        self.assertEqual(len(export(session, ["csv", "merged", "trials", "imotions", "xdf"])), 4)
        with self.assertRaisesRegex(SessionError, "it has no session.json"):
            load(self.folder)
        (self.folder / "session.json").write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(SessionError, "is damaged"):
            load(self.folder)
        (self.folder / "session.json").write_text('{"format": "other"}', encoding="utf-8")
        with self.assertRaisesRegex(SessionError, "does not belong"):
            load(self.folder)


class FullDisk(FolderTest):
    def test_the_data_wait_until_there_is_space(self):
        with mock.patch.object(recorder, "WRITE_EVERY_S", 0.02), mock.patch.object(recorder, "SYNC_EVERY_S", 0.05):
            writer = SessionWriter(self.folder / "a", {"format": "OpenBioRecorder session", "start_host": START, "unix_minus_host": 0},
                                   START)
            one = spec("eeg", "EEG", ["Fz"], 500)
            writer.add_stream(one)
            self.assertTrue(until(lambda: "eeg" in writer._files))
            file, full = writer._files["eeg"], [False]
            real = file.handle

            class Disk:                         # takes half of what it should and then reports that it is full
                def write(self, data):
                    if full[0]:
                        real.write(data[:len(data) // 2])
                        raise OSError(errno.ENOSPC, "No space left on device")
                    return real.write(data)

                def __getattr__(self, name):
                    return getattr(real, name)
            file.handle = Disk()
            for k in range(60):
                full[0] = 15 <= k < 40
                t = START + np.arange(10 * k, 10 * k + 10) / 500.0
                writer.data("eeg", t, t, t[:, None] - START)
                if k == 38:
                    self.assertTrue(until(lambda: "No space left" in writer.error))
                recorder.time.sleep(0.004)
            self.assertTrue(until(lambda: not writer.error))
            writer.close(stop_host=START + 2)
        session = load(self.folder / "a")
        self.assertEqual(len(session["eeg"]), 600)
        np.testing.assert_allclose(session["eeg"]["Fz"], np.arange(600) / 500.0, atol=1e-6)

    def test_one_bad_chunk_does_not_end_the_recording(self):
        writer = SessionWriter(self.folder / "a", {"format": "OpenBioRecorder session", "start_host": START, "unix_minus_host": 0}, START)
        writer.add_stream(spec("eeg", "EEG", ["Fz"], 500))
        t = START + np.arange(10) / 500.0
        writer.data("eeg", t, t, np.ones((10, 1)))
        writer.data("eeg", t, t, np.ones((9, 1)))
        writer.data("eeg", t + 0.02, t + 0.02, np.ones((10, 1)))
        writer.close(stop_host=START + 1)
        self.assertIn("could not be written", writer.error)
        self.assertEqual(len(load(self.folder / "a")["eeg"]), 20)


class Exports(FolderTest):
    def setUp(self):
        super().setUp()
        self.session = three_sensors(self.folder / "a")

    def test_merged_table(self):
        m = merged_table(self.session)
        self.assertEqual(len(m), 10000)                                     # the EMG has the highest rate
        t = m["time_s"].to_numpy()
        for column, factor in (("eeg_Fz", 10), ("eeg_Cz", -1), ("emg_Flexor", 2), ("gaze_x", 100), ("gaze_y", 50), ("imu_gyro_x", 1)):
            values = m[column].to_numpy(float)
            fine = np.isfinite(values)
            np.testing.assert_allclose(values[fine], t[fine] * factor, atol=2e-3, err_msg=column)
            empty = t[~fine]
            if column.startswith("eeg"):
                self.assertTrue(((empty > 3.99) & (empty < 4.501) | (empty > 9.99)).all())
                self.assertGreater(((empty > 4) & (empty < 4.5)).sum(), 495)
            else:
                self.assertTrue((empty > 9.98).all(), column)
        self.assertEqual(sorted(t[m["blink"] == 1])[0], 2.0)
        self.assertAlmostEqual(t[m["blink"] == 1].max(), 2.2, places=3)
        self.assertEqual(m.loc[m["marker"] != "", ["time_s", "marker"]].values.tolist(), [[2.5, "hello, world"], [8.0, "from outside"]])
        self.assertEqual(m.loc[(t > 1.02) & (t < 2.49), "trial"].unique().tolist(), [1])
        self.assertTrue(m.loc[(t > 2.51) & (t < 3.0), "trial"].isna().all())
        self.assertEqual(m.loc[(t > 3.02) & (t < 4.49), "task"].unique().tolist(), ["Grasp"])

    def test_a_lower_rate_averages(self):
        m = merged_table(self.session, 50.0)
        self.assertEqual(len(m), 500)
        middle = m[(m["time_s"] > 0.1) & (m["time_s"] < 3.9)]
        np.testing.assert_allclose(middle["emg_Flexor"], middle["time_s"] * 2, atol=2e-3)
        np.testing.assert_allclose(middle["gaze_x"], middle["time_s"] * 100, atol=0.51)

    def test_files(self):
        files = {f.relative_to(self.session.folder).as_posix() for f in export(self.session, ["csv", "merged", "trials"],
                                                                               names="{number:03d}_T{task_number}{repeat:02d}")}
        self.assertEqual(files, {"aligned/eeg.csv", "aligned/emg.csv", "aligned/gaze.csv", "aligned/imu.csv", "aligned/eye_events.csv",
                                 "aligned/trials.csv", "aligned/columns.csv", "merged.csv", "trials/001_T101.csv", "trials/002_T201.csv",
                                 "trials/004_T202.csv"})                    # trial 3 was marked as bad
        eeg = pd.read_csv(self.session.folder / "aligned" / "eeg.csv")
        np.testing.assert_allclose(eeg["Fz"], eeg["time_s"] * 10, atol=1e-5)
        one = pd.read_csv(self.session.folder / "trials" / "002_T201.csv")
        self.assertAlmostEqual(one["time_from_cue_s"].min(), -1.0, places=2)
        self.assertAlmostEqual(one["time_from_cue_s"].max(), 2.49, places=2)
        self.assertAlmostEqual(one["time_s"].iloc[0], 2.01, places=3)       # 1 s before the cue was on the screen
        with self.assertRaisesRegex(ValueError, "Names can use"):
            export(self.session, "trials", names="{wrong}")
        with self.assertRaisesRegex(ValueError, "There is no export"):
            export(self.session, "pdf")

    def test_imotions_layout(self):
        files = export(self.session, "imotions")
        self.assertEqual([f.name for f in files], ["001_Reach_01.csv", "002_Grasp_01.csv", "004_Grasp_02.csv"])
        lines = files[0].read_text(encoding="utf-8-sig").splitlines()
        start = next(k for k, line in enumerate(lines) if line.startswith("#DATA")) + 1
        table = pd.read_csv(files[0], skiprows=start, encoding="utf-8-sig", low_memory=False)
        self.assertEqual(list(table.columns[:8]), ["Row", "Timestamp", "EventSource", "SlideEvent", "StimType", "Duration",
                                                   "CollectionPhase", "SourceStimuliName"])
        self.assertEqual((table["SlideEvent"].iloc[0], table["SlideEvent"].iloc[-1]), ("StartSlide", "EndSlide"))
        self.assertTrue(table["Timestamp"].is_monotonic_increasing)
        self.assertAlmostEqual(table["Timestamp"].iloc[-1], 1490.0, places=3)
        gaze = table.dropna(subset=["ET_GazeLeftx"])
        np.testing.assert_allclose(gaze["ET_GazeLeftx"], (gaze["Timestamp"] / 1000 + 1.01) * 100, atol=1e-3)
        np.testing.assert_allclose(gaze["ET_AccX"], 9.80665, atol=1e-6)
        np.testing.assert_allclose(gaze[["ET_HeadRotationPitch", "ET_HeadRotationYaw", "ET_HeadRotationRoll"]].iloc[0], [90, 0, 7])

    def test_head_angles(self):
        half = np.deg2rad(30) / 2
        for axis, expected in ((0, [120, 0, 7]), (1, [90, 0, 37]), (2, [90, 30, 7])):
            q = np.zeros(4)
            q[0], q[axis + 1] = np.cos(half), np.sin(half)
            np.testing.assert_allclose(head_angles(*(np.array([v]) for v in q))[0], expected, atol=1e-9)

    @unittest.skipUnless(importlib.util.find_spec("scipy"), "scipy is not installed")
    def test_matlab(self):
        from scipy.io import loadmat
        data = loadmat(export(self.session, "mat")[0], simplify_cells=True)
        np.testing.assert_allclose(data["eeg"]["data"][:, 0], data["eeg"]["time_s"] * 10, atol=2e-5)
        self.assertEqual(list(data["eeg"]["channels"]), ["Fz", "Cz"])
        self.assertEqual(list(data["trials"]["task"]), ["Reach", "Grasp", "Reach", "Grasp"])
        self.assertEqual(data["info"]["participant"], "P1")

    @unittest.skipUnless(importlib.util.find_spec("pyxdf"), "pyxdf is not installed")
    def test_xdf(self):
        import pyxdf
        path = str(export(self.session, "xdf")[0])
        for smooth, error_s in ((False, 1e-5), (True, 1e-3)):               # True is what pyxdf does by itself
            by_name = {s["info"]["name"][0]: s for s in pyxdf.load_xdf(path, dejitter_timestamps=smooth)[0]}
            self.assertEqual(set(by_name), {"Test eeg", "Test emg", "Test gaze", "Test imu", "Test eye_events", "Markers"})
            eeg = by_name["Test eeg"]
            measured = np.isfinite(eeg["time_series"][:, 0])
            self.assertEqual((len(measured), (~measured).sum()), (5000, 250))       # the gap is there, as empty rows
            np.testing.assert_allclose(eeg["time_series"][measured, 0] / 10, eeg["time_stamps"][measured], atol=error_s)
        self.assertEqual([c["label"][0] for c in eeg["info"]["desc"][0]["channels"][0]["channel"]], ["Fz", "Cz"])
        texts = [v[0] for v in by_name["Markers"]["time_series"]]
        self.assertIn("cue: Reach", texts)
        self.assertEqual(by_name["Markers"]["time_stamps"][texts.index("hello, world")], 2.5)

    def test_find_sessions(self):
        three_sensors(self.folder / "study" / "P2" / "b", 2.0)
        self.assertEqual([p.name for p in find_sessions(self.folder)], ["b", "a"])


class Units(unittest.TestCase):
    def test_biosignalsplux(self):
        np.testing.assert_allclose(plux_emg([0, 32768, 65536]), [-1.5, 0.0, 1.5])
        counts = 32768 + np.round(500 * np.sin(np.arange(1000)))[:, None]
        self.assertTrue(are_counts(counts))
        self.assertFalse(are_counts(counts / 65536 - 0.5))
        plux = spec("emg", "EMG", ["a"], 1000, device={"program": "OpenSignals"})
        values, unit, note = convert(plux, counts)
        self.assertEqual((unit, bool(note)), (["mV"], True))
        np.testing.assert_allclose(values, (counts / 65536 - 0.5) * 3)
        self.assertIs(convert(plux, counts, "none")[0], counts)
        self.assertIs(convert(spec("emg", "EMG", ["a"], 1000), counts)[0], counts)         # another device: no guess
        self.assertEqual(convert(spec("emg", "EMG", ["a"], 1000), counts, "plux-emg")[1], ["mV"])


class Report(FolderTest):
    def test_remarks(self):
        t = np.arange(0, 10, 1 / 500)
        flat = np.column_stack([np.sin(t), t * 0])
        late = np.arange(3, 6, 1 / 1000)
        session = build(self.folder / "a", [(spec("eeg", "EEG", ["Fz", "Cz"], 500), t, flat),
                                            (spec("emg", "EMG", ["Flexor"], 1000), late, np.sin(late))])
        texts = " ".join(r["text"] for r in remarks(session))
        for part in ("EEG: no signal in Cz.", "EMG begins 3 s after the start.", "EMG ends 4 s before the stop."):
            self.assertIn(part, texts)
        fine = three_sensors(self.folder / "b", gap=(20, 20))
        self.assertEqual(remarks(fine)[0]["text"], "All sensors recorded from start to stop.")
        lossy = three_sensors(self.folder / "c")
        self.assertIn("EEG: 5.0 % of the samples did not arrive (1 gaps, the longest 0.50 s).", [r["text"] for r in remarks(lossy)])

    def test_page(self):
        path = write_report(three_sensors(self.folder / "a", note="<script>alert(1)</script>"))
        page = path.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert", page)
        self.assertEqual(page.count("<figure>"), 4)
        for number in range(4):
            data = page.split(f'id="d{number}">')[1].split("</script>")[0]
            self.assertEqual(json.loads(data)["s"], 10.0)
        self.assertNotIn("http", page.replace("http-equiv", ""))            # works without the internet


class Gaps(FolderTest):
    def test_times_of_gaps(self):
        session = three_sensors(self.folder / "a")
        gaps = session.stream("eeg").timing.gaps
        self.assertEqual([(round(g.start, 3), round(g.seconds, 3), g.samples) for g in gaps], [(3.998, 0.502, 250)])
        self.assertIsInstance(gaps[0], clock.Gap)

    def test_latency_moves_the_times(self):
        t = np.arange(0, 10, 0.002)
        session = build(self.folder / "a", [(spec("eeg", "EEG", ["Fz"], 500, latency_ms=30.0), t, t)])
        table = session["eeg"]
        np.testing.assert_allclose(table["time_s"], table["Fz"] - 0.030, atol=1e-5)
        self.assertGreaterEqual(table["time_s"].min(), 0.0)


if __name__ == "__main__":
    unittest.main()
