"""The tests of OpenBioRecorder. Run them all from the folder of the project with:  python -m unittest

During the tests LSL stays on this computer, and every test program only sees its own streams.
"""
import atexit
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

if importlib.util.find_spec("openbiorecorder") is None:                 # a fresh copy that is not installed
    sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

_folder = tempfile.mkdtemp(prefix="openbiorecorder-test-")
atexit.register(shutil.rmtree, _folder, ignore_errors=True)
_settings = Path(_folder) / "lsl_api.cfg"
_settings.write_text(f"[multicast]\nResolveScope = machine\n[lab]\nSessionID = openbiorecorder-test-{os.getpid()}\n[log]\nlevel = -3\n",
                     encoding="utf-8")
os.environ["LSLAPICFG"] = str(_settings)
