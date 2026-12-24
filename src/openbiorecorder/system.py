"""Small helpers for the computer: folders, names, and keeping it awake while it records."""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from pathlib import Path


def settings_folder() -> Path:
    """Where the program keeps the last settings. ``OPENBIORECORDER_HOME`` moves it."""
    return Path(os.environ.get("OPENBIORECORDER_HOME") or Path.home() / ".openbiorecorder")


def recordings_folder() -> Path:
    """Where recordings go when the study does not name a folder. ``OPENBIORECORDER_RECORDINGS`` moves it."""
    return Path(os.environ.get("OPENBIORECORDER_RECORDINGS") or Path.home() / "OpenBioRecordings")


def safe_name(text: str, default: str) -> str:
    """Text as a folder name that works on Windows, macOS and Linux."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", str(text)).strip(" .")[:80].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name += "_"
    return name or default


def install_command(package: str) -> str:
    """The command that adds a Python package to the Python that runs this program."""
    python = f'"{sys.executable}"' if " " in sys.executable else sys.executable
    return f"{python} -m pip install {package}"


def open_folder(path: Path) -> None:
    """Shows a folder in the file manager."""
    if sys.platform == "win32":
        os.startfile(str(path))                                 # noqa: S606 (a folder that this program created)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def computer() -> dict:
    """Facts about the computer that help to read a recording. No computer name, no user name."""
    system = platform.system()
    release = platform.release()
    if system == "Windows" and sys.getwindowsversion().build >= 22000:
        release = "11"
    return {"system": f"{system} {release}".strip(), "python": platform.python_version()}


class Awake:
    """Keeps the computer awake, and this program at full speed, between ``on`` and ``off``."""

    def __init__(self):
        self.helper = None

    def on(self) -> None:
        try:
            if sys.platform == "win32":
                import ctypes
                # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
                _full_speed()
            elif sys.platform == "darwin" and self.helper is None:
                self.helper = subprocess.Popen(["caffeinate", "-di", "-w", str(os.getpid())])
        except Exception:                                       # a computer that may sleep is no reason to stop
            pass

    def off(self) -> None:
        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            elif self.helper is not None:
                self.helper.terminate()
                self.helper = None
        except Exception:
            pass


def _full_speed() -> None:
    """Windows slows programs down whose window is in the background; a recorder must keep its pace."""
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):
        _fields_ = [("version", wintypes.ULONG), ("control", wintypes.ULONG), ("state", wintypes.ULONG)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    state = State(1, 0x1 | 0x4, 0)                              # full speed, exact timers
    kernel.SetProcessInformation(kernel.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state))
