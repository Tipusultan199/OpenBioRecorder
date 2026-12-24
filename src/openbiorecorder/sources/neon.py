"""Pupil Labs Neon glasses, read directly from the phone that runs the Neon Companion app.

Three streams come over the network: gaze with the state of the eyes, head motion, and eye events (fixations, saccades
and blinks). The phone stamps every sample with its own clock. The difference between the clock of the phone and the
clock of this computer is measured all through the recording with short round trips to the phone.
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time
from types import SimpleNamespace

import numpy as np

from .. import clock
from ..stream import StreamSpec
from ..system import install_command
from .base import NotReady, Source

PORT = 8080                         # the port of the Companion app
CLOCK_EVERY_S = 5.0                 # how often the clock of the phone is measured
STATUS_EVERY_S = 20.0               # how often the phone is asked about its battery
FIRST_DATA_S = 15.0                 # how long the first gaze sample may take ...
SILENT_S = 5.0                      # ... and how long the gaze may pause before a new connection is made
EVENT_FIELDS = ("start_gaze_x", "start_gaze_y", "end_gaze_x", "end_gaze_y", "mean_gaze_x", "mean_gaze_y",
                "amplitude_pixels", "amplitude_angle_deg", "mean_velocity", "max_velocity")
EVENT_UNITS = ["", "s", "s", "px", "px", "px", "px", "px", "px", "px", "deg", "px/s", "px/s"]
IMU_CHANNELS = ["gyro_x", "gyro_y", "gyro_z", "acc_x", "acc_y", "acc_z", "quaternion_w", "quaternion_x",
                "quaternion_y", "quaternion_z"]
IMU_UNITS = ["deg/s"] * 3 + ["g"] * 3 + [""] * 4
# The phone stamps the head motion 11 to 14 ms after its arrival at the computer, which cannot be. Moving the stamps back
# to the arrival is not enough, because the phone also needs time to read the sensor and to send the data. With this
# much time for it, the rotations of head and eyes in eight long recordings agree to about 5 ms.
IMU_LEAST_DELAY_MS = 8.0


def library() -> SimpleNamespace:
    """The parts of the Pupil Labs library that are used here, or a clear message."""
    try:
        import pupil_labs.realtime_api as api
        from pupil_labs.realtime_api.discovery import discover_devices
        from pupil_labs.realtime_api.streaming import receive_eye_events_data, receive_gaze_data, receive_imu_data
    except ImportError:
        raise NotReady("The package for the Neon glasses is missing. Install it with: "
                       + install_command("pupil-labs-realtime-api")) from None
    for name in ("rtp", "rtp.session", "rtsp_client", "aiortsp", "aiortsp.rtsp.reader", "aiortsp.rtsp.session",
                 "aiortsp.rtsp.connection"):
        logging.getLogger(name).disabled = True         # they repeat every second what is said here once
    return SimpleNamespace(Device=api.Device, discover=discover_devices, gaze=receive_gaze_data, imu=receive_imu_data,
                           events=receive_eye_events_data)


async def _discover(api, seconds: float, only_first: bool = False) -> list[dict]:
    found = []
    async for d in api.discover(seconds):
        found.append({"name": (d.name.split(":") + [d.name])[1], "address": d.addresses[0], "port": d.port})
        if only_first:
            break
    return found


def find_devices(seconds: float = 6.0) -> list[dict]:
    """Phones with the Companion app on the network."""
    return asyncio.run(_discover(library(), seconds))


async def phone_clock(address: str, port: int, count: int = 30) -> tuple[float, float]:
    """``clock.now()`` minus the clock of the phone, and how far off that can be, from ``count`` round trips.

    The phone answers with its time in whole milliseconds. The slower half of the round trips is left out: their
    delay is rarely the same in both directions.
    """
    reader, writer = await asyncio.wait_for(asyncio.open_connection(address, port), 4.0)
    trips = []
    try:
        for k in range(count + 1):
            question = struct.pack("!Q", time.time_ns() // 1_000_000)
            a = clock.now()
            writer.write(question)
            answer = await asyncio.wait_for(reader.readexactly(16), 2.0)
            b = clock.now()
            if k and answer[:8] == question:                            # the first round trip is always slow
                trips.append((b - a, (a + b) / 2.0 - (struct.unpack("!Q", answer[8:])[0] + 0.5) / 1000.0))
            await asyncio.sleep(0.004)
    finally:
        writer.close()
    trips = np.array(trips)
    quick = trips[trips[:, 0] <= np.median(trips[:, 0])]
    return float(quick[:, 1].mean()), float(quick[:, 0].mean() / 2.0)


class Pipe:
    """The way of one stream from the phone into the rig: single samples in, packets out."""

    def __init__(self, source: "NeonSource", spec: StreamSpec):
        self.source, self.spec = source, spec
        self.feed = None
        self.rows: list[tuple] = []                     # (time stamp, arrival, values)
        self.last = -np.inf

    def add(self, stamp: float, values) -> None:
        self.last = clock.now()
        self.rows.append((float(stamp), self.last, values))

    def flush(self) -> None:
        """Hands on what has come in since the last time."""
        if not self.rows or (self.feed is None and self.spec.rate < 0 and len(self.rows) < 60):
            return
        stamps, arrivals, values = zip(*self.rows)
        if self.feed is None:
            if self.spec.rate < 0:                      # the settings in the app decide the rate: measure it
                self.spec.rate = self.source.measured_rate(self.spec.id, stamps)
            self.feed = self.source.open(self.spec)
            self.feed.offset(*self.source.offset)
        self.rows = []
        self.feed.push(stamps, values, None, arrivals)


class NeonSource(Source):
    """The three streams of a Neon."""

    retry_s = 3.0

    def __init__(self, rig, slot: str, settings):
        super().__init__(rig, slot, settings)
        self.offset = (0.0, 0.0)                        # clock.now() minus the clock of the phone, uncertainty
        self.rates: dict[str, float] = {}
        self.loop = None
        self.device = None
        self.phone_records = False

    def connection(self) -> None:
        try:
            asyncio.run(self._connection(library()))
        finally:
            self.loop = self.device = None

    async def _connection(self, api) -> None:
        host, port = await self._address(api)
        async with api.Device(host, port) as device:
            status = await self._status(device, host)
            self._plugged_in(status)
            echo = (host, status.phone.time_echo_port)
            if not echo[1]:
                raise NotReady("The Companion app on the phone is too old. Update it in the app store of the phone.")
            self.offset = await phone_clock(*echo)
            self.loop, self.device = asyncio.get_running_loop(), device
            self.info = {"connection": "Pupil Labs Neon", "hardware": status.hardware.version,
                         "module": status.hardware.module_serial}
            self.name = status.phone.device_name
            self.pipes: dict[str, Pipe] = {}
            jobs = [self._gaze(api, status.direct_gaze_sensor().url), self._watch(device, host),
                    self._measure_clock(echo)]
            for sensor, job in ((status.direct_imu_sensor(), self._imu), (status.direct_eye_events_sensor(), self._events)):
                if sensor is not None and sensor.connected:
                    jobs.append(self._keep_going(job, api, sensor.url))
            tasks = [asyncio.create_task(job) for job in jobs]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()                       # raises what went wrong
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self._flush()

    async def _address(self, api) -> tuple[str, int]:
        host, _, port = self.settings.address.strip().partition(":")
        if host:
            return host, int(port) if port.isdigit() else PORT
        self.say("connecting", "Looking for the glasses on the network ...")
        found = await _discover(api, 8.0, only_first=True)
        if not found:
            raise NotReady("No Neon was found on the network. Open the Companion app, connect the phone and this computer "
                           "to the same WiFi, or type in the address that the app shows under Streaming.")
        return found[0]["address"], found[0]["port"]

    async def _status(self, device, host: str):
        try:
            return await asyncio.wait_for(device.get_status(), 6.0)
        except (OSError, asyncio.TimeoutError):         # the errors of aiohttp's connections are OSErrors as well
            raise NotReady(f"The phone does not answer at {host}. Open the Companion app and check that the phone and this "
                           "computer are in the same network.") from None

    @staticmethod
    def _plugged_in(status) -> None:
        gaze = status.direct_gaze_sensor()
        if gaze is None or not gaze.connected:
            raise NotReady("The phone answers, but the glasses are not connected to it. Plug them into the phone and wait "
                           "until the Companion app shows them.")

    # ------------------------------------------------------------------------------------------------- the streams
    async def _gaze(self, api, url: str) -> None:
        kind = None
        async for g in api.gaze(url, run_loop=True):
            if type(g) is not kind:                     # the settings in the app decide what a sample contains
                kind = type(g)
                self._flush()
                names = [f for f in g._fields if f != "timestamp_unix_seconds"]
                self.pipes["gaze"] = Pipe(self, StreamSpec("gaze", "GAZE", "Neon gaze", names, [unit_of(n) for n in names],
                                                           -1.0, "stamps", device=self.info))
            self.pipes["gaze"].add(g.timestamp_unix_seconds, [float(getattr(g, n)) for n in names])

    async def _imu(self, api, url: str) -> None:
        self.pipes["imu"] = pipe = Pipe(self, StreamSpec("imu", "IMU", "Neon head motion", IMU_CHANNELS, IMU_UNITS, -1.0,
                                                         "stamps", least_delay_ms=IMU_LEAST_DELAY_MS, device=self.info))
        empty = 0
        async for m in api.imu(url, run_loop=True):
            q = m.quaternion
            if m.timestamp_unix_seconds < 1e9 or not (q.w or q.x or q.y or q.z):
                empty += 1
                if empty == 50:                         # the motion sensor of the glasses can hang
                    self.warn("The motion sensor of the glasses sends no data. Unplug the glasses from the phone for "
                              "5 seconds.")
                continue
            if empty:
                empty = 0
                self.warn("")
            pipe.add(m.timestamp_unix_seconds, [*m.gyro_data, *m.accel_data, q.w, q.x, q.y, q.z])

    async def _events(self, api, url: str) -> None:
        self.pipes["eye_events"] = pipe = Pipe(self, StreamSpec(
            "eye_events", "EYE_EVENTS", "Neon eye events", ["event", "start_s", "end_s", *EVENT_FIELDS], EVENT_UNITS, 0.0,
            "stamps", device=self.info))
        async for e in api.events(url, run_loop=True):
            if hasattr(e, "end_time_ns"):               # the onsets are left out: the whole event follows
                end = e.end_time_ns / 1e9
                pipe.add(end, [e.event_type, e.start_time_ns / 1e9, end,
                               *(getattr(e, name, np.nan) for name in EVENT_FIELDS)])

    async def _keep_going(self, job, api, url: str) -> None:
        """Head motion and events: a problem with them does not stop the gaze."""
        while True:
            try:
                await job(api, url)
            except asyncio.CancelledError:
                raise
            except Exception as problem:
                self.rig.note(self.slot, "note", f"{type(problem).__name__}: {problem}")
            await asyncio.sleep(3.0)

    # --------------------------------------------------------------------------------------------- clock and watch
    async def _measure_clock(self, echo) -> None:
        await asyncio.sleep(1.0)                        # the first reading can be off while the radio of the phone wakes up
        while True:
            try:
                self.offset = await phone_clock(*echo)
                for pipe in list(self.pipes.values()):
                    if pipe.feed is not None:
                        pipe.feed.offset(*self.offset)
            except (OSError, ValueError, IndexError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                pass                                    # the watch notices when the phone is gone
            await asyncio.sleep(CLOCK_EVERY_S)

    async def _watch(self, device, host: str) -> None:
        """Hands the samples on, notices when they stop, and ends the connection when the program closes."""
        begin = asked = clock.now()
        while not self.stopping.is_set():
            await asyncio.sleep(0.02)
            self._flush()
            now = clock.now()
            gaze = self.pipes.get("gaze")
            if gaze is not None and gaze.feed is not None:
                self.say("on", f"Receiving gaze from {self.name}")
            if (now - gaze.last > SILENT_S) if gaze is not None else (now - begin > FIRST_DATA_S):
                self._plugged_in(await self._status(device, host))
                raise NotReady("The phone answers, but no gaze arrives. Allow the program in the firewall for private "
                               "networks, and check that no WiFi setting blocks connections between devices.")
            if now - asked > STATUS_EVERY_S:
                asked = now
                status = await self._status(device, host)
                self._plugged_in(status)
                if status.phone.battery_level <= 15:
                    self.warn("The battery of the phone is almost empty. Connect a charger.")
                elif self.warning.startswith("The battery"):
                    self.warn("")

    def _flush(self) -> None:
        for pipe in list(self.pipes.values()):
            pipe.flush()

    def measured_rate(self, name: str, stamps) -> float:
        """Samples per second. The first measurement counts, so that a new connection continues the same stream."""
        step = np.diff(np.sort(np.asarray(stamps, float)))
        usual = float(np.median(step))
        if np.mean(np.abs(step - usual) < 0.05 * usual) < 0.6:      # the motion sensor sends uneven steps
            usual = float(np.mean(step[step < 2.5 * usual]))
        rate = 1.0 / usual if usual > 0 else 200.0
        if name not in self.rates or abs(self.rates[name] / rate - 1.0) > 0.25:
            self.rates[name] = float(round(rate))
        return self.rates[name]

    # ------------------------------------------------------------------------- the phone's own recording (optional)
    def recording(self, on: bool) -> None:
        if self.settings.record_on_phone:
            self._ask_phone(self._phone_recording(on))

    def marker(self, label: str, t_host: float) -> None:
        if self.phone_records and self.device is not None:
            self._ask_phone(self.device.send_event(label, int((t_host - self.offset[0]) * 1e9)))

    async def _phone_recording(self, on: bool) -> None:
        if on:
            await self.device.recording_start()
            self.phone_records = True
        elif self.phone_records:
            self.phone_records = False
            await self.device.recording_stop_and_save()

    def _ask_phone(self, request) -> None:
        """Sends a request to the phone from another thread, without waiting for the answer."""
        async def ask():
            try:
                await asyncio.wait_for(request, 10.0)
            except Exception as problem:
                self.rig.note(self.slot, "problem", f"The phone refused a request: {problem or type(problem).__name__}")
        loop = self.loop
        if loop is None or loop.is_closed():
            request.close()
            self.rig.note(self.slot, "problem", "The phone is not connected: its own recording does not follow.")
        else:
            asyncio.run_coroutine_threadsafe(ask(), loop)


def unit_of(name: str) -> str:
    """The unit of a gaze channel."""
    if name in ("x", "y") or name.startswith("mono_"):
        return "px"
    if name.startswith(("pupil_diameter", "eyeball_center", "eyelid_aperture")):
        return "mm"
    return "rad" if name.startswith("eyelid_angle") else ""
