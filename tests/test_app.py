"""The app over its web interface, in the order a person would use it, and the command line."""
import contextlib
import copy
import io
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from openbiorecorder import __version__, cli, load
from openbiorecorder.study import Study
from openbiorecorder.web.server import App, make_server
from tests.helpers import FolderTest, three_sensors, until


class AppTest(FolderTest):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"OPENBIORECORDER_HOME": str(self.folder / "home"), "OPENBIORECORDER_RECORDINGS": str(self.folder / "recordings")})
        patch.start()
        self.addCleanup(patch.stop)

    def serve(self, **app) -> App:
        self.app = App(**app)
        self.server = make_server(self.app)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.app.close)
        return self.app

    def raw(self, path, data=None, **headers) -> tuple[int, bytes]:
        request = urllib.request.Request(self.base + path, data, {k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as problem:
            with problem:
                return problem.code, problem.read()

    def call(self, path, body=None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        return json.loads(self.raw(path, data, **({"Content_Type": "application/json"} if data else {}))[1])

    def refused(self, path, body, text) -> None:
        answer = self.call(path, body)
        self.assertFalse(answer["ok"], path)
        self.assertIn(text, answer["error"])


class Demo(AppTest):
    def test_a_whole_session(self):
        study = Study.from_dict({**{s: {"use": True, "device": "simulated"} for s in ("eeg", "emg", "eye")}, "name": "App test",
                                 "trials": {"use": True, "tasks": ["A", "B"], "repeats": 1, "first_rest_s": 0, "rest_s": 0.2,
                                            "rest_extra_s": 0, "cue_s": 0.5},
                                 "recording": {"exports": ["csv"], "lsl_markers": False}})
        study.save(self.folder / "study.toml")
        self.serve(study_path=self.folder / "study.toml")
        sensors = lambda: self.call("/api/state")["rig"]["sensors"]
        self.assertTrue(until(lambda: all(s["sending"] for s in sensors().values()), 20), sensors())
        time.sleep(1.0)
        shown = self.call("/api/signals?seconds=5&bins=300")["streams"]
        self.assertEqual([s["modality"] for s in shown], ["EEG", "EMG", "GAZE", "IMU"])
        settings = self.call("/api/study")["study"]

        started = self.call("/api/start", {"participant": "P1", "note": "a note"})
        self.assertTrue(started["ok"], started)
        folder = started["folder"]
        self.refused("/api/start", {}, "already running")
        other = copy.deepcopy(settings)
        other["eeg"]["use"] = False
        self.refused("/api/study", {"study": other}, "Stop the recording")
        self.refused("/api/synctest", {"action": "start"}, "Stop the recording")
        self.refused("/api/export", {"folder": folder, "kinds": ["csv"]}, "still running")
        self.refused("/api/trials", {"action": "go"}, "not running")
        self.refused("/api/marker", {"label": " "}, "needs a label")
        self.refused("/api/marker", {"label": "x", "time": "soon"}, "could not convert")
        self.assertTrue(self.call("/api/marker", {"label": "Hello"})["recorded"])
        time.sleep(0.6)
        self.assertAlmostEqual(self.call("/api/marker", {"label": "Before", "time": time.time() - 0.5})["time_s"],
                               self.call("/api/state")["rig"]["seconds"] - 0.5, delta=0.3)
        self.assertEqual([m["label"] for m in self.call("/api/state")["rig"]["marks"]], ["Hello", "Before"])

        self.assertTrue(self.call("/api/trials", {"action": "start"})["ok"])
        self.refused("/api/trials", {"action": "start"}, "already running")
        self.refused("/api/start", {}, "already running")
        self.assertIsNotNone(self.call("/api/state")["trials"])             # the second start changed nothing
        reported = set()

        def participant() -> bool:
            screen = self.call("/api/screen")
            for item in screen["items"]:
                if item["kind"] == "cue" and item["at"] <= screen["now"] and item["id"] not in reported:
                    reported.add(item["id"])
                    self.call("/api/shown", {"id": item["id"], "t": item["at"] + 0.004})
            return self.call("/api/state")["trials"]["state"] == "finished"
        self.assertTrue(until(participant, 10))
        self.assertTrue(self.call("/api/trials", {"action": "start"})["ok"])        # the same trials once more
        self.assertTrue(until(lambda: self.call("/api/state")["trials"]["trial"] == 3, 5))
        self.assertTrue(self.call("/api/stop", {})["ok"])
        trials = load(folder).trials
        self.assertEqual((trials["trial"].tolist(), trials["ok"].tolist()), ([1, 2, 3], [True, True, False]))
        self.assertTrue((trials["shown_s"] - trials["planned_s"]).head(2).between(0.0039, 0.0041).all())
        self.refused("/api/stop", {}, "No recording")
        self.assertTrue(until(lambda: self.call("/api/state")["jobs"][folder]["state"] != "running", 20))
        self.assertEqual(self.call("/api/state")["jobs"][folder]["state"], "done")

        listed = self.call("/api/sessions")["sessions"]
        self.assertEqual([(s["folder"], s["participant"], s["note"], s["report"]) for s in listed], [(folder, "P1", "a note", True)])
        status, page = self.raw("/report?folder=" + urllib.parse.quote(folder))
        self.assertEqual((status, b"<svg" in page), (200, True))
        for outside in ("C:/Windows", "/etc", str(self.folder), folder + "/../.."):
            self.assertEqual(self.raw("/report?folder=" + urllib.parse.quote(outside))[0], 404)
            self.refused("/api/open", {"folder": outside}, "not a recording")
        self.assertTrue(self.call("/api/export", {"folder": folder, "kinds": ["trials", "xdf", "nonsense"]})["ok"])
        self.assertTrue(until(lambda: self.call("/api/state")["jobs"][folder]["text"] == "4 files are ready", 20))
        self.assert_one_job_at_a_time(folder)

        other["emg"]["use"] = False                                     # only the glasses
        self.assertTrue(self.call("/api/study", {"study": other})["ok"])
        self.assertEqual([s["state"] for s in sensors().values()], ["off", "off", "on"])
        self.refused("/api/synctest", {"action": "start"}, "two or three")
        self.assertEqual(Study.load(self.folder / "study.toml").used, ["eye"])       # stored

    def assert_one_job_at_a_time(self, folder):
        """The button is pressed again before the files are there."""
        busy, together = [], []

        def slow(session, kinds):
            busy.append(kinds)
            together.append(len(busy))
            time.sleep(0.1)
            busy.pop()
            return []
        with mock.patch("openbiorecorder.web.server.export", slow):
            for _ in range(3):
                self.assertTrue(self.call("/api/export", {"folder": folder, "kinds": ["csv"]})["ok"])
            self.assertTrue(until(lambda: not any(t.is_alive() for t in self.app._work), 20))
        self.assertEqual(together, [1, 1, 1])
        self.assertEqual(self.call("/api/state")["jobs"][folder], {"state": "done", "text": "The report is ready"})

    def test_quitting_makes_the_files_of_the_recording(self):
        self.serve(demo=True)
        self.assertTrue(until(lambda: self.app.rig.wait_ready(0.1), 20))
        folder = Path(self.call("/api/start", {"participant": "P1"})["folder"])
        time.sleep(0.6)
        self.app.close()
        self.assertEqual([(folder / name).exists() for name in ("report.html", "aligned/eeg.csv", "aligned/columns.csv")], [True] * 3)
        self.assertFalse(list(folder.rglob("*.part")))

    def test_settings(self):
        self.serve()
        before = self.call("/api/study")["study"]
        toml = self.raw("/study.toml")[1].decode()
        self.assertEqual(self.call("/api/study", {"toml": "\ufeff" + toml})["study"], before)
        self.refused("/api/study", {"toml": "not [ a study"}, "not a study file")
        self.refused("/api/study", {"toml": "colour = 1"}, "no setting 'colour'")
        before["trials"]["cue_s"] = -1
        self.refused("/api/study", {"study": before}, "cue_s must be between")
        self.refused("/api/start", {}, "No sensor is connected")
        self.assertEqual(self.call("/api/sessions")["sessions"], [])

    def test_other_websites_are_refused(self):
        self.serve()
        for name in ("/", "/participant", "/app.js", "/app.css"):
            self.assertEqual(self.raw(name)[0], 200)
        self.assertEqual(self.raw("/../server.py")[0], 404)
        self.assertEqual(self.raw("/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.raw("/api/state", Origin="http://evil.example")[0], 403)
        self.assertEqual(self.raw("/api/quit", b"{}", Content_Type="application/json", Origin="http://evil.example")[0], 403)
        self.assertEqual(self.raw("/api/quit", b"x=1", Content_Type="application/x-www-form-urlencoded")[0], 403)
        self.assertEqual(self.raw("/api/quit", b"{", Content_Type="application/json")[0], 400)
        self.assertEqual(self.raw("/api/nothing", b"{}", Content_Type="application/json")[0], 404)
        self.assertFalse(self.app.quit.is_set())

    def test_a_damaged_study_file_is_kept(self):
        (self.folder / "home").mkdir()
        file = self.folder / "home" / "study.toml"
        file.write_text("name = 5", encoding="utf-8")
        self.serve()
        self.assertIn("could not be used", self.call("/api/state")["problem"])
        self.assertTrue(self.call("/api/study", {"study": self.call("/api/study")["study"]})["ok"])
        self.assertEqual(file.read_text(encoding="utf-8"), "name = 5")
        self.assertTrue((self.folder / "home" / "study_new.toml").exists())


class CommandLine(AppTest):
    def run_command(self, *arguments) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = cli.main([str(a) for a in arguments])
            except SystemExit as end:
                code = end.code
        return code, out.getvalue()

    def test_commands(self):
        self.assertEqual(self.run_command("--version"), (0, f"OpenBioRecorder {__version__}\n"))
        path = self.folder / "my_study.toml"
        self.assertEqual(self.run_command("new", path)[0], 0)
        self.assertEqual(Study.load(path).name, "my study")
        self.assertEqual(self.run_command("new", path), (1, f"openbiorecorder: {path} exists already.\n"))
        code, text = self.run_command("check", path)
        self.assertEqual((code, "uses no sensor" in text), (1, True))

        folder = three_sensors(self.folder / "a").folder
        code, text = self.run_command("info", folder)
        self.assertEqual(code, 0)
        self.assertIn("eeg: 2 channels, 4,750 samples, 500.00 per second, 250 lost, longest gap 0.50 s", text)
        self.assertIn("4 trials (3 usable), 2 markers", text)
        code, text = self.run_command("export", folder, "--to", "merged", "trials", "--rate", "100", "--before", "0")
        self.assertEqual((code, len(text.splitlines())), (0, 4))
        self.assertEqual(len((folder / "merged.csv").read_text(encoding="utf-8").splitlines()), 1001)
        self.assertEqual(self.run_command("report", folder), (0, f"{folder / 'report.html'}\n"))
        self.assertEqual(self.run_command("synctest", folder)[0], 1)
        code, text = self.run_command("info", self.folder / "nothing")
        self.assertEqual((code, "is not a recording" in text), (1, True))
        self.assertEqual(self.run_command("export", folder)[0], 2)


if __name__ == "__main__":
    unittest.main()
