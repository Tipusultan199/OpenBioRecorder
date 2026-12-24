"""The command line. ``openbiorecorder`` alone opens the app in the browser."""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from . import GUIDE, __version__

EXAMPLES = """
examples:
  openbiorecorder                                     open the app in the browser
  openbiorecorder demo                                the same with simulated sensors
  openbiorecorder find                                sensors on the network
  openbiorecorder check my_study.toml                 are all sensors of this study ready?
  openbiorecorder record my_study.toml -p P01         record without the browser
  openbiorecorder export FOLDER --to csv merged xdf   convert a recording
"""


# --------------------------------------------------------------------------------------------------------- the app
def app(args) -> int:
    from .web.server import run
    return run(args.study, demo=False, port=args.port, browser=not args.no_browser)


def demo(args) -> int:
    from .web.server import run
    return run(None, demo=True, port=args.port, browser=not args.no_browser)


# --------------------------------------------------------------------------------------------------------- sensors
def find(_) -> int:
    from .sources import NotReady
    from .sources.lsl import find_streams, fits, program_of
    from .sources.neon import find_devices
    from .study import SLOT_NAMES, SLOTS
    print("LSL streams (EEG and EMG programs, eye trackers, markers):")
    try:
        streams = find_streams(3.0)
        for d in streams:
            use = " or ".join(SLOT_NAMES[s] for s in SLOTS if fits(d, s)) or "other data"
            rate = f"{d['rate']:g} Hz" if d["rate"] else "irregular"
            program = f", {program_of(d)}" if program_of(d) else ""
            print(f"  {d['name']}: type {d['type'] or '-'}, {d['channels']} channels, {rate}{program} ({use})")
        if not streams:
            print("  none. Start the program of the device and turn its LSL output on.")
    except NotReady as problem:
        print(f"  {problem}")
    print("Pupil Labs Neon:", flush=True)
    try:
        phones = find_devices()
        for d in phones:
            print(f"  {d['name']}: address {d['address']}")
        if not phones:
            print("  none. Open the Companion app; the phone and this computer must be in the same network.")
    except NotReady as problem:
        print(f"  {problem}")
    return 0


def _show_sensors(rig) -> bool:
    """One line per sensor and remark. True when every sensor sends good data."""
    from .study import SLOT_NAMES
    fine = True
    for slot in rig.sources:
        sensor = rig.status()["sensors"][slot]
        fine &= sensor["sending"]
        print(f"  {'ok     ' if sensor['sending'] else 'MISSING'} {SLOT_NAMES[slot]}: {sensor['message']}")
        for s in sensor["streams"]:
            if s["modality"] == "EYE_EVENTS":
                continue
            rate = f"{s['rate_now']:.0f} samples per second" if s["rate_now"] else "waiting for data"
            print(f"          {s['id']}: {len(s['channels'])} channels, {rate}")
            for c in s["checks"]:
                if c["level"] in ("warning", "problem"):
                    fine = False
                    print(f"          {s['id']}: {c['text']}")
        if sensor["warning"]:
            fine = False
            print(f"          {sensor['warning']}")
    return fine


def check(args) -> int:
    from .rig import Rig
    from .study import Study, StudyError
    study = Study.load(args.study)
    if not study.used:
        raise StudyError("This study uses no sensor. Set use = true for EEG, EMG or eye tracking.")
    print(f"Connecting the sensors of {study.name} ...", flush=True)
    with Rig(study) as rig:
        if rig.wait_ready(args.wait):
            time.sleep(6.0)                                 # enough data for the signal checks
        fine = _show_sensors(rig)
        print(f"  Free space: {rig.free_disk():.0f} GB in {rig.base_folder()}")
    print("Ready to record." if fine else "Please look at the remarks above.")
    return 0 if fine else 1


def record(args) -> int:
    from .export import export
    from .report import write_report
    from .rig import Rig
    from .session import load
    from .study import Study
    study = Study.load(args.study)
    with Rig(study) as rig:
        print("Connecting ...", flush=True)
        if not rig.wait_ready(args.wait):
            _show_sensors(rig)
            raise RuntimeError("Nothing was recorded, because a sensor of the study is missing.")
        rig.start(args.participant, args.note)
        print(f"Recording to {rig.folder}\nType a text and press Enter to store a marker. Press Ctrl+C to stop.", flush=True)
        if sys.stdin is not None and sys.stdin.isatty():
            def listen() -> None:
                for line in sys.stdin:
                    if line.strip() and rig.recording:
                        rig.mark(line.strip())
            threading.Thread(target=listen, daemon=True).start()
        lost: set[str] = set()
        try:
            while rig.recording and not (args.seconds and rig.status()["seconds"] >= args.seconds):
                time.sleep(0.2)
                missing = {slot for slot in rig.sources if not rig.sending(slot)}
                for slot in missing - lost:
                    print(f"No data from {slot.upper()}: {rig.sources[slot].message}", flush=True)
                for slot in lost - missing:
                    print(f"{slot.upper()} is back.", flush=True)
                lost = missing
        except KeyboardInterrupt:
            print()
        folder = rig.stop()
    session = load(folder)
    write_report(session)
    export(session, study.recording.exports)
    _describe(session)
    return 0


# ------------------------------------------------------------------------------------------------------ recordings
def _describe(session) -> None:
    from .report import remarks, seconds
    info = session.info
    print(f"{info.get('participant') or 'No participant name'}, {info.get('study', '')}, recorded "
          f"{str(info.get('started', ''))[:19].replace('T', ' ')}, {seconds(session.duration)}\n  {session.folder}")
    for name, s in session.streams.items():
        if s.spec.rate:
            gap = max((g.seconds for g in s.timing.gaps), default=0.0)
            missing = "skipped by the eye tracker" if s.spec.modality == "GAZE" else "lost"
            print(f"  {name}: {len(s.spec.channels)} channels, {len(s.times):,} samples, {s.timing.rate:.2f} per second, "
                  f"{s.timing.lost:,} {missing}, longest gap {gap:.2f} s")
        else:
            print(f"  {name}: {len(s.times):,} events")
    trials, events = session.trials, session.events
    marks = int(events["kind"].isin(["marker", "lsl"]).sum()) if len(events) else 0
    print(f"  {len(trials)} trials ({int(trials['ok'].sum()) if len(trials) else 0} usable), {marks} markers")
    for r in remarks(session):
        print(f"  {'' if r['level'] == 'good' else r['level'].upper() + ': '}{r['text']}")


def info(args) -> int:
    from .session import load
    for folder in args.folder:
        _describe(load(folder))
    return 0


def report(args) -> int:
    from .report import write_report
    from .session import load
    for folder in args.folder:
        print(write_report(load(folder)))
    return 0


def convert(args) -> int:
    from .export import export
    from .session import load
    options = {k: v for k, v in (("rate", args.rate), ("before", args.before), ("after", args.after), ("names", args.names))
               if v is not None}
    for folder in args.folder:
        for path in export(load(folder), args.to, **options):
            print(path)
    return 0


def synctest(args) -> int:
    from .session import load
    from .synctest import describe, measure
    result = measure(load(args.folder))
    print(describe(result))
    return 0 if result.ok else 1


# ----------------------------------------------------------------------------------------------------------- others
def new(args) -> int:
    from .study import Study
    path = Path(args.file)
    if path.exists():
        raise ValueError(f"{path} exists already.")
    Study(name=path.stem.replace("_", " ")).save(path)
    print(f"{path} was written. Every setting is explained here: {GUIDE}/study_file.md")
    return 0


def simulate(args) -> int:
    from .simulate import run
    return run([s for s in ("eeg", "emg") if args.only in (None, s)], args.seconds)


def selftest(_) -> int:
    from .selftest import run
    return run()


def make_parser() -> argparse.ArgumentParser:
    from .web import PORT
    parser = argparse.ArgumentParser(prog="openbiorecorder", epilog=EXAMPLES,
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     description="Records EEG, EMG and eye tracking together, on one clock.")
    parser.add_argument("--version", action="version", version=f"OpenBioRecorder {__version__}")
    parser.add_argument("--study", metavar="FILE", help="open the app with this study file")
    commands = parser.add_subparsers(title="commands", metavar="")

    def add(name: str, call, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        command.set_defaults(call=call)
        return command

    showing = add("demo", demo, "open the app with simulated sensors")
    for p in (parser, showing):
        p.add_argument("--port", type=int, default=PORT, help=f"port of the app on this computer (usually {PORT})")
        p.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.set_defaults(call=app)

    add("find", find, "list the sensors on the network")
    p = add("check", check, "connect the sensors of a study and check their signals")
    p.add_argument("study", metavar="STUDY.toml")
    p.add_argument("--wait", type=float, default=30.0, metavar="S", help="how long to wait for the sensors (30)")
    p = add("record", record, "record without the browser")
    p.add_argument("study", metavar="STUDY.toml")
    p.add_argument("-p", "--participant", default="", help="code of the participant, for example P01")
    p.add_argument("--note", default="")
    p.add_argument("--seconds", type=float, default=0.0, metavar="S", help="stop after this time (otherwise Ctrl+C)")
    p.add_argument("--wait", type=float, default=30.0, metavar="S", help="how long to wait for the sensors (30)")

    p = add("info", info, "show what a recording contains")
    p.add_argument("folder", nargs="+")
    p = add("export", convert, "convert recordings to other formats")
    p.add_argument("folder", nargs="+")
    p.add_argument("--to", nargs="+", required=True, choices=("csv", "merged", "trials", "imotions", "xdf", "mat"))
    p.add_argument("--rate", type=float, metavar="HZ", help="merged, trials: rows per second (otherwise the fastest sensor)")
    p.add_argument("--before", type=float, metavar="S", help="trials: seconds before the cue (1)")
    p.add_argument("--after", type=float, metavar="S", help="trials: seconds after the end (1)")
    p.add_argument("--names", help="trials, imotions: file names, for example {number:03d}_{task}_{repeat:02d}")
    p = add("report", report, "write the report of a recording")
    p.add_argument("folder", nargs="+")
    p = add("synctest", synctest, "measure the delays between the sensors from a recording with taps")
    p.add_argument("folder")

    p = add("new", new, "write a new study file")
    p.add_argument("file", metavar="STUDY.toml")
    p = add("simulate", simulate, "send simulated EEG and EMG over LSL, like NIC2 and OpenSignals")
    p.add_argument("--only", choices=("eeg", "emg"))
    p.add_argument("--seconds", type=float, default=0.0, metavar="S", help="stop after this time (otherwise Ctrl+C)")
    add("selftest", selftest, "check the installation with simulated sensors")
    return parser


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")            # old consoles cannot show every character
    args = make_parser().parse_args(arguments)
    try:
        return args.call(args)
    except KeyboardInterrupt:
        return 130
    except Exception as problem:
        from .session import SessionError
        from .sources import NotReady
        if not isinstance(problem, (ValueError, RuntimeError, OSError, SessionError, NotReady)):
            raise
        print(f"openbiorecorder: {problem}", file=sys.stderr)
        return 1
