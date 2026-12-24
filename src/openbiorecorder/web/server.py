"""The app. It runs on this computer only (127.0.0.1) and is used in the web browser.

Other programs on the same computer can send markers:

    POST http://127.0.0.1:8765/api/marker     {"label": "stimulus on"}
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import __version__, clock, system
from ..export import EXPORTS, export
from ..report import seconds, write_report
from ..rig import Rig
from ..session import SessionError, find_sessions, load
from ..study import SLOTS, Study, StudyError, to_toml, tomllib
from ..synctest import describe, measure
from ..trials import TrialRunner
from . import PORT
from .live import signals

HERE = Path(__file__).parent
PAGES = {"/": ("index.html", "text/html"), "/participant": ("participant.html", "text/html"),
         "/app.js": ("app.js", "text/javascript"), "/app.css": ("app.css", "text/css")}
SYNC_NAME = "Sync test"


def demo_study() -> Study:
    """Three simulated sensors and a short list of trials."""
    study = Study(name="Demo")
    for slot in SLOTS:
        study.sensor(slot).use, study.sensor(slot).device = True, "simulated"
    study.trials.use, study.trials.tasks = True, ["Reach", "Grasp", "Lift", "Release"]
    study.trials.repeats, study.trials.first_rest_s, study.trials.rest_s, study.trials.cue_s = 3, 3.0, 2.0, 3.0
    study.markers = ["Participant moved", "Electrode checked", "Question"]
    return study


class App:
    """The state behind the pages, and everything the buttons do."""

    def __init__(self, study_path=None, demo: bool = False):
        self.demo = demo
        self.path = None if demo else Path(study_path) if study_path else system.settings_folder() / "study.toml"
        self.problem = ""
        study = demo_study() if demo else Study()
        if self.path and self.path.exists():
            try:
                study = Study.load(self.path)
            except StudyError as problem:
                self.problem = f"The study file could not be used: {problem}"
                self.path = self.path.with_name(self.path.stem + "_new.toml")       # keep the file as it is
        elif study_path:
            raise StudyError(f"There is no file {study_path}.")
        self.rig = Rig(study)
        self.runner: TrialRunner | None = None
        self.changes = 1                            # goes up with every change of the study
        self.jobs: dict[str, dict] = {}             # folder: {state, text}
        self._work: list[threading.Thread] = []
        self._one_job = threading.Lock()            # the jobs run one after the other
        self.sync = {"state": "idle", "text": "", "until": 0.0, "delays": {}}
        self.quit = threading.Event()
        self._lock = threading.RLock()
        self._sessions: dict[Path, tuple] = {}
        self.rig.connect()

    @property
    def study(self) -> Study:
        return self.rig.study

    # ----------------------------------------------------------------------------------------------------- reading
    def state(self, _=None) -> dict:
        now = clock.now()
        return {
            "app": "OpenBioRecorder", "version": __version__, "now": now, "demo": self.demo, "problem": self.problem,
            "changes": self.changes, "rig": self.rig.status(), "trials": self.runner.status() if self.runner else None,
            "jobs": self.jobs, "sync": {**self.sync, "left_s": max(0.0, self.sync["until"] - now)},
            "base": str(self.rig.base_folder()),
        }

    def get_study(self, _=None) -> dict:
        return {"study": self.study.to_dict(), "changes": self.changes, "path": str(self.path or "")}

    def signals(self, query: dict) -> dict:
        length = min(max(float(query.get("seconds", 10)), 2.0), 30.0)
        width = int(min(max(float(query.get("bins", 500)), 50), 2000))
        return signals(self.rig, length, width, query.get("filter", "1") != "0")

    def screen(self, _=None) -> dict:
        return {"now": clock.now(), "items": self.runner.screen() if self.runner else [],
                "recording": self.rig.recording, "study": self.study.name}

    def find(self, query: dict) -> dict:
        """Devices on the network, for the lists on the Sensors page."""
        if query.get("what") == "neon":
            from ..sources.neon import find_devices
            return {"devices": find_devices()}
        from ..sources.lsl import find_streams, fits, program_of
        return {"devices": [{"name": d["name"], "type": d["type"], "channels": d["channels"], "rate": d["rate"],
                             "program": program_of(d), "fits": [s for s in SLOTS if fits(d, s)]}
                            for d in find_streams(2.0) if d["format"] != "string"]}

    def sessions(self, _=None) -> dict:
        """The recordings in the folder of the study settings, newest first."""
        out = []
        for folder in find_sessions(self.rig.base_folder())[:300]:
            file = folder / "session.json"
            try:
                stamp = file.stat().st_mtime
                if self._sessions.get(folder, (0, None))[0] != stamp:
                    info = json.loads(file.read_text(encoding="utf-8"))
                    length = None if info.get("stop_host") is None else info["stop_host"] - info["start_host"]
                    self._sessions[folder] = (stamp, {
                        "folder": str(folder), "study": info.get("study", ""), "participant": info.get("participant", ""),
                        "note": info.get("note", ""), "started": str(info.get("started", ""))[:19].replace("T", " "),
                        "length": seconds(length) if length is not None else "",
                        "streams": [s["id"] for s in info.get("streams", []) if s["modality"] != "EYE_EVENTS"],
                        "closed": length is not None})
                entry = dict(self._sessions[folder][1])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            entry["running"] = self.rig.recording and folder == self.rig.folder
            entry["report"] = (folder / "report.html").exists()
            entry["job"] = self.jobs.get(str(folder))
            out.append(entry)
        return {"sessions": out, "base": str(self.rig.base_folder()), "exports": list(EXPORTS)}

    def _session_folder(self, folder) -> Path:
        """Only recordings below the recordings folder can be opened from the pages."""
        path, base = Path(str(folder)).resolve(), self.rig.base_folder().resolve()
        if base not in path.parents or not (path / "session.json").exists():
            raise ValueError("This is not a recording in the recordings folder.")
        return path

    # ----------------------------------------------------------------------------------------------------- the study
    def set_study(self, body: dict) -> dict:
        """New settings. Sensors whose settings changed are connected again."""
        if "toml" in body:                      # a study file from another computer
            try:
                new = Study.from_dict(tomllib.loads(body["toml"].lstrip("\ufeff")))
            except tomllib.TOMLDecodeError as problem:
                raise ValueError(f"This is not a study file: {problem}") from None
        else:
            new = Study.from_dict(body["study"])
        with self._lock:
            old = self.study
            changed = [slot for slot in SLOTS if new.sensor(slot) != old.sensor(slot)]
            if self.rig.recording and (changed or new.recording.folder != old.recording.folder):
                raise ValueError("Stop the recording before you change the sensors or the folder.")
            self.rig.study = new
            self.changes += 1
            if self.path:
                new.save(self.path)
            for slot in changed:
                same = {**vars(old.sensor(slot)), "latency_ms": 0} == {**vars(new.sensor(slot)), "latency_ms": 0}
                if same:                                # only the delay changed: no new connection needed
                    for feed in self.rig.feeds.values():
                        if feed.slot == slot:
                            feed.spec.latency_ms = new.sensor(slot).latency_ms
                elif new.sensor(slot).use:
                    self.rig.connect(slot)
                else:
                    self.rig.disconnect(slot)
            self.rig.listen()
        return self.get_study()

    def connect(self, body: dict) -> dict:
        self.rig.connect(body["slot"])
        return {}

    # ------------------------------------------------------------------------------------------------- the recording
    def start(self, body: dict) -> dict:
        with self._lock:
            folder = self.rig.start(str(body.get("participant", "")).strip(), str(body.get("note", "")).strip())
            self.runner = None                      # the trials of the recording before
        return {"folder": str(folder)}

    def stop(self, _=None) -> dict:
        with self._lock:
            if self.runner and self.runner.running:
                self.runner.stop()
            folder = self.rig.stop()
        self._job(folder, self.study.recording.exports)
        return {"folder": str(folder)}

    def _job(self, folder: Path, kinds) -> None:
        """Report and exports in the background, so that the next recording can start right away."""
        busy = {"state": "running", "text": "Preparing the files ..."}

        def work():
            with self._one_job:
                self.jobs[str(folder)] = busy
                try:
                    session = load(folder)
                    write_report(session)
                    files = export(session, kinds)
                    text = f"{len(files) + 1} files are ready" if files else "The report is ready"
                    self.jobs[str(folder)] = {"state": "done", "text": text}
                except Exception as problem:
                    self.jobs[str(folder)] = {"state": "failed", "text": f"{type(problem).__name__}: {problem}"}
        self.jobs[str(folder)] = busy
        self._work = [t for t in self._work if t.is_alive()] + [threading.Thread(target=work, name="export", daemon=True)]
        self._work[-1].start()

    def export(self, body: dict) -> dict:
        folder = self._session_folder(body["folder"])
        if self.rig.recording and folder == self.rig.folder:
            raise ValueError("This recording is still running.")
        kinds = [k for k in body.get("kinds", []) if k in EXPORTS]
        self._job(folder, kinds)
        return {}

    def open(self, body: dict) -> dict:
        folder = body.get("folder")
        system.open_folder(self._session_folder(folder) if folder else self._base())
        return {}

    def _base(self) -> Path:
        base = self.rig.base_folder()
        base.mkdir(parents=True, exist_ok=True)
        return base

    def marker(self, body: dict) -> dict:
        """A marker from a button, a key or another program. ``time`` is a Unix time, if the program knows it."""
        label = str(body.get("label", "")).strip()[:200]
        if not label:
            raise ValueError("The marker needs a label.")
        when = float(body["time"]) - clock.unix_minus_host() if body.get("time") else None
        t = self.rig.mark(label, when, detail=str(body.get("detail", ""))[:500])
        return {"recorded": self.rig.recording, "time_s": t - self.rig.started if self.rig.recording else None}

    def trials(self, body: dict) -> dict:
        action = body.get("action")
        if action == "start":
            with self._lock:
                if not self.rig.recording:
                    raise ValueError("Start the recording first.")
                if self.runner and self.runner.running:
                    raise ValueError("The trials are already running.")
                self.runner = TrialRunner(self.rig, self.study.trials, first=self.runner.next_number if self.runner else 1)
                self.runner.start()
        elif self.runner is None:
            raise ValueError("The trials are not running.")
        elif action in ("go", "pause", "repeat", "stop"):
            getattr(self.runner, action)()
        else:
            raise ValueError(f"Unknown action {action!r}.")
        return {"trials": self.runner.status()}

    def shown(self, body: dict) -> dict:
        if self.runner:
            self.runner.shown(int(body["id"]), float(body["t"]))
        return {}

    # ------------------------------------------------------------------------------------------------- the sync test
    def synctest(self, body: dict) -> dict:
        action = body.get("action")
        if action == "start":
            if self.rig.recording:
                raise ValueError("Stop the recording first.")
            if len([s for s in SLOTS if self.rig.sending(s)]) < 2:
                raise ValueError("The sync test needs two or three connected sensors.")
            self.rig.start(SYNC_NAME)
            person = getattr(self.rig, "person", None)
            if person is not None:                      # simulated sensors: the simulated person taps
                at = self.rig.started + 1.5
                for _ in range(18):
                    person.tap(at)
                    at += 0.9 + 0.35 * person.rng.random()
            self.sync = {"state": "running", "text": "", "until": clock.now() + 25.0, "delays": {}}
            threading.Thread(target=self._finish_sync, name="synctest", daemon=True).start()
        elif action == "save":
            data = self.study.to_dict()
            for slot, value in self.sync["delays"].items():
                data[slot]["latency_ms"] = value
            self.set_study({"study": data})
            self.sync = {**self.sync, "state": "saved"}
        elif action == "close":
            self.sync = {"state": "idle", "text": "", "until": 0.0, "delays": {}}
        return {"sync": self.sync}

    def _finish_sync(self) -> None:
        while clock.now() < self.sync["until"] and self.rig.recording:
            time.sleep(0.1)
        try:
            folder = self.rig.stop()
            result = measure(load(folder))
            self.sync = {"state": "done" if result.ok else "failed", "text": describe(result), "until": 0.0,
                         "delays": {d.stream: d.latency_ms for d in result.delays if d.latency_ms == d.latency_ms}}
        except Exception as problem:
            self.sync = {"state": "failed", "text": str(problem), "until": 0.0, "delays": {}}

    def stop_program(self, _=None) -> dict:
        self.quit.set()
        return {}

    def close(self) -> None:
        if self.runner and self.runner.running:
            self.runner.stop()
        if self.rig.recording:
            self.stop()
        self.rig.close()
        for thread in self._work:                   # the files of the last recording may not be ready yet
            thread.join(timeout=300)

    GET = {"/api/state": state, "/api/study": get_study, "/api/signals": signals, "/api/screen": screen,
           "/api/find": find, "/api/sessions": sessions}
    POST = {"/api/study": set_study, "/api/connect": connect, "/api/start": start, "/api/stop": stop,
            "/api/marker": marker, "/api/trials": trials, "/api/shown": shown, "/api/export": export, "/api/open": open,
            "/api/synctest": synctest, "/api/quit": stop_program}


class Handler(BaseHTTPRequestHandler):
    """Serves the pages and the JSON calls. Requests from other websites are refused."""

    protocol_version = "HTTP/1.1"
    app: App
    port: int

    def log_message(self, *_) -> None:
        pass

    def _allowed(self) -> bool:
        ours = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if self.headers.get("Host", "") not in ours:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://{host}" for host in ours}

    def _send(self, data: bytes, kind: str, status: int = 200, **headers) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, data: dict, status: int = 200) -> None:
        self._send(json.dumps(data, separators=(",", ":")).encode("utf-8"), "application/json", status)

    def _call(self, call, argument) -> None:
        try:
            self._json({"ok": True, **call(self.app, argument)})
        except (ValueError, KeyError, TypeError, RuntimeError, SessionError, OSError) as problem:
            text = f"The request is missing {problem}." if isinstance(problem, KeyError) else str(problem)
            self._json({"ok": False, "error": text}, 400)
        except Exception as problem:
            self._json({"ok": False, "error": f"{type(problem).__name__}: {problem}"}, 500)

    def do_GET(self) -> None:
        if not self._allowed():
            return self._send(b"refused", "text/plain", 403)
        url = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            if url.path in PAGES:
                name, kind = PAGES[url.path]
                self._send((HERE / name).read_bytes(), kind)
            elif url.path in App.GET:
                self._call(App.GET[url.path], query)
            elif url.path == "/report":
                self._send((self.app._session_folder(query.get("folder", "")) / "report.html").read_bytes(), "text/html")
            elif url.path == "/study.toml":
                self._send(to_toml(self.app.study.to_dict()).encode("utf-8"), "application/toml",
                           Content_Disposition='attachment; filename="study.toml"')
            else:
                self._send(b"not found", "text/plain", 404)
        except (ValueError, OSError) as problem:
            self._send(str(problem).encode("utf-8"), "text/plain", 404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if 0 <= length <= 2_000_000 else b""
        if not self._allowed() or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._send(b"refused", "text/plain", 403)
        call = App.POST.get(urlsplit(self.path).path)
        if call is None:
            return self._send(b"not found", "text/plain", 404)
        try:
            data = json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self._json({"ok": False, "error": "The request is not valid JSON."}, 400)
        self._call(call, data)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False         # on Windows two programs could otherwise share one port

    def handle_error(self, request, client_address) -> None:
        pass                            # a browser that closes a connection early is no error


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1.0) as answer:
            return json.load(answer).get("app") == "OpenBioRecorder"
    except Exception:
        return False


def make_server(app: App, port: int = 0) -> Server:
    """A server for the app; port 0 takes any free port."""
    handler = type("AppHandler", (Handler,), {"app": app})
    server = Server(("127.0.0.1", port), handler)
    handler.port = server.server_address[1]
    return server


def run(study_path=None, demo: bool = False, port: int = PORT, browser: bool = True) -> int:
    """Runs the app until it is closed with the Quit button or with Ctrl+C."""
    with socket.socket() as probe:
        busy = probe.connect_ex(("127.0.0.1", port)) == 0
    if busy and _already_running(port):
        print(f"OpenBioRecorder is already running at http://127.0.0.1:{port}")
        if browser:
            webbrowser.open(f"http://127.0.0.1:{port}")
        return 0
    app = App(study_path, demo)
    server = make_server(app, 0 if busy else port)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    print(f"OpenBioRecorder {__version__} is running: {url}\nKeep this window open. Press Ctrl+C here, or Quit in the app, "
          "to close the program.", flush=True)
    if browser:
        webbrowser.open(url)
    try:
        while not app.quit.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    print("Closing ...", flush=True)
    app.close()
    server.shutdown()
    return 0
