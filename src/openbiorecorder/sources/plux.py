"""biosignalsplux hub, read directly with the Python library of its maker (experimental).

The usual way to record this hub is its own program, OpenSignals, with the LSL output turned on (see lsl.py). This
connection works without OpenSignals. It needs the file plux.pyd (Windows) or plux.so (macOS, Linux) from
https://github.com/pluxbiosignals/python-samples in the folder .openbiorecorder/plux of the home folder.

The sensors sit in the ports 1, 2, 3 ... of the hub, in the order of the channel names in the settings.
"""
from __future__ import annotations

import importlib
import sys

from .. import clock
from ..stream import StreamSpec
from ..system import settings_folder
from .base import NotReady, Source

BITS = 16
PACKET_S = 0.01             # samples are handed on in packets of this length
SILENT_S = 3.0              # without a sample for this long the hub is lost


def library():
    """The library of PLUX, or a clear message."""
    folder = settings_folder() / "plux"
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    try:
        plux = importlib.import_module("plux")
    except ImportError:
        plux = None
    if not hasattr(plux, "SignalsDev"):                 # an unrelated package on PyPI has the same name
        raise NotReady("The library of PLUX is missing. Copy its file plux.pyd (Windows) or plux.so (macOS, Linux) for "
                       f"Python {sys.version_info[0]}.{sys.version_info[1]} from github.com/pluxbiosignals/python-samples "
                       f"into the folder {folder}. With the program OpenSignals no library is needed: choose LSL.")
    return plux


class PluxSource(Source):
    """The EMG sensors of one hub."""

    def connection(self) -> None:
        plux = library()
        labels = [w for w in self.settings.channels if w.strip()] or ["EMG 1", "EMG 2", "EMG 3", "EMG 4"]
        if len(labels) > 8:
            raise NotReady(f"The settings name {len(labels)} channels, but a hub has at most 8.")
        rate = self.settings.rate or 1000.0
        hub = self._hub(plux)
        try:
            self.feed = self.open(StreamSpec("emg", "EMG", "biosignalsplux", labels, [""] * len(labels), rate, "grid",
                                             counter=True, device={"connection": "biosignalsplux"}))
            self.waiting, self.seen = [], clock.now()
            hub.setTimeout(500)
            hub.start(int(rate), list(range(1, len(labels) + 1)), BITS)
            hub.loop()                                  # calls onRawFrame and onTimeout until one of them returns True
            self.hand_on()
            if self.state != "on" and not self.stopping.is_set():
                raise NotReady("The hub is connected but sends no data. Switch it off and on again.")
        finally:
            for end in (hub.stop, hub.close):
                try:
                    end()
                except Exception:                       # the hub may be gone already
                    pass

    def _hub(self, plux):
        source = self

        class Hub(plux.SignalsDev):
            def __init__(self, address):
                plux.SignalsDev.__init__(address)       # as in the samples of PLUX

            def onRawFrame(self, number, data):
                now = clock.now()
                source.waiting.append((now, number, data))
                if now - source.waiting[0][0] >= PACKET_S:
                    source.hand_on()
                return source.stopping.is_set()

            def onTimeout(self):                        # nothing has come for half a second
                source.hand_on()
                return source.stopping.is_set() or clock.now() - source.seen > SILENT_S

        address = self.settings.address.strip()
        if not address:
            self.say("connecting", "Looking for the hub ...")
            found = plux.BaseDev.findDevices()
            if not found:
                raise NotReady("No hub was found. Switch it on, or type in its address, which is printed on its back.")
            address = found[0][0]
        try:
            return Hub(address)
        except Exception as problem:
            raise NotReady(f"The hub {address} does not answer ({problem}). Switch it on, pair it with this computer and "
                           "close OpenSignals.") from None

    def hand_on(self) -> None:
        """Passes the waiting samples to the rig."""
        if self.waiting:
            times, numbers, values = zip(*self.waiting)
            self.waiting, self.seen = [], times[-1]
            self.feed.push(times, values, numbers, times)
            self.say("on", "Receiving biosignalsplux")
