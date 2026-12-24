"""What all sensor connections have in common.

To add a device, write a class with one method, ``connection``: open the device, describe its streams with
``self.open(spec)``, push every chunk with ``feed.push(...)`` until ``self.stopping`` is set, and return or raise when
the device is gone. The base class runs it in its own thread and connects again.
"""
from __future__ import annotations

import threading


class NotReady(Exception):
    """The device is not there yet. The text tells the user what to do; the program keeps trying."""


class Source(threading.Thread):
    """One sensor connection in its own thread. It connects again by itself until it is stopped."""

    retry_s = 2.0

    def __init__(self, rig, slot: str, settings):
        super().__init__(name=f"{slot}-{settings.device}", daemon=True)
        self.rig = rig
        self.slot = slot
        self.settings = settings
        self.state = "connecting"           # connecting, on, problem, off
        self.message = "Connecting ..."
        self.warning = ""                   # something the user should know while the data come in
        self.stopping = threading.Event()
        self.feeds: list = []

    def connection(self) -> None:
        """One connection, from opening the device until it is lost or ``stopping`` is set."""
        raise NotImplementedError

    def open(self, spec):
        """Announces a stream and returns the feed that takes its data."""
        if self.settings.latency_ms and not spec.latency_ms:
            spec.latency_ms = self.settings.latency_ms
        if self.settings.timing != "auto":
            spec.timing = self.settings.timing
        feed = self.rig.open(self.slot, spec)
        if feed not in self.feeds:
            self.feeds.append(feed)
        return feed

    def say(self, state: str, message: str) -> None:
        if (state, message) != (self.state, self.message):
            self.state, self.message = state, message
            self.rig.note(self.slot, state, message)

    def warn(self, text: str) -> None:
        """Shows a warning next to the sensor; "" takes it away."""
        if text != self.warning:
            self.warning = text
            if text:
                self.rig.note(self.slot, "warning", text)

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                self.connection()
                if self.state == "on" and not self.stopping.is_set():
                    self.say("connecting", "The connection was lost. Connecting again ...")
            except NotReady as problem:
                self.say("connecting", str(problem))
            except Exception as problem:
                self.say("problem", f"{type(problem).__name__}: {problem}")
            for feed in self.feeds:
                feed.connected = False
            self.stopping.wait(self.retry_s)
        self.say("off", "")

    def stop(self) -> None:
        self.stopping.set()

    # a device that can do something of its own when a recording starts, stops or gets a marker overrides these
    def recording(self, on: bool) -> None:
        pass

    def marker(self, label: str, t_host: float) -> None:
        pass


def own_labels(spec_channels: list[str], wanted: list[str]) -> tuple[list[str], str]:
    """The user's channel names when their number fits, and a remark when it does not."""
    wanted = [w for w in wanted if w.strip()]
    if not wanted:
        return spec_channels, ""
    if len(wanted) == len(spec_channels):
        return wanted, ""
    return spec_channels, (f"The settings name {len(wanted)} channels, but the device sends {len(spec_channels)}. "
                           "The names from the device are used.")
