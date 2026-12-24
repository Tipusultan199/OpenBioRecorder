"""OpenBioRecorder: records EEG, EMG and eye tracking together, on one clock.

    import openbiorecorder

    session = openbiorecorder.load("OpenBioRecordings/My study/P01/2026-12-23_10-15-00")
    session["eeg"]          # a pandas table: time_s and one column per channel
    session.events          # markers and trials on the same time axis
"""
from __future__ import annotations

__version__ = "0.1.0"
GUIDE = "https://github.com/Tipusultan199/OpenBioRecorder/blob/main/docs"
__all__ = ["Rig", "Study", "StreamSpec", "load", "__version__"]


def __getattr__(name: str):
    """The public names are loaded when they are first used, so that the program starts quickly."""
    if name == "Rig":
        from .rig import Rig
        return Rig
    if name == "Study":
        from .study import Study
        return Study
    if name == "StreamSpec":
        from .stream import StreamSpec
        return StreamSpec
    if name == "load":
        from .session import load
        return load
    raise AttributeError(f"module 'openbiorecorder' has no attribute {name!r}")
