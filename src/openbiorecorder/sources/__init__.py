"""Connections to the sensors."""
from __future__ import annotations

from .base import NotReady, Source


def make_source(rig, slot: str, settings) -> Source:
    """The connection for one sensor of the study."""
    if settings.device == "lsl":
        from .lsl import LslSource as Kind
    elif settings.device == "neon":
        from .neon import NeonSource as Kind
    elif settings.device == "plux":
        from .plux import PluxSource as Kind
    elif settings.device == "brainflow":
        from .brainflow import BrainFlowSource as Kind
    elif settings.device == "simulated":
        from .simulated import SimulatedSource as Kind
    else:
        raise ValueError(f"unknown device {settings.device!r}")
    return Kind(rig, slot, settings)


__all__ = ["NotReady", "Source", "make_source"]
