"""A stand-in for the phone of the Neon glasses, for the tests.

It answers on this computer like the Companion app: status and commands over HTTP, the time echo, and three data
streams over RTSP. The gaze x coordinate, the gyroscope x value and the mean gaze x of the events carry the true time of
the sample, so that a test can compare it with the time in the recording.
"""
from __future__ import annotations

import asyncio
import json
import struct
import threading
import time

import numpy as np

SCALE = 10.0            # value in the data = seconds since the start of the stand-in x 10


class FakePhone:
    def __init__(self, ahead_s: float = 0.022, imu_clock_s: float = 0.0, imu_empty: bool = False, skip: float = 0.08):
        self.begin = time.perf_counter()
        self.ahead, self.imu_clock, self.imu_empty, self.skip = ahead_s, imu_clock_s, imu_empty, skip
        self.plugged_in, self.battery, self.paused = True, 80, False
        self.requests: list[tuple] = []             # (path, body) of every command
        self.port = self.rtsp_port = self.echo_port = 0
        self.rng = np.random.default_rng(0)
        self._ready = threading.Event()
        self.thread = threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True)
        self.thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("the stand-in phone did not start")

    def clock(self, t: float) -> float:
        """The clock of the phone (Unix seconds): 1.234 s off and 20 ppm too fast."""
        return 1.75e9 + 1.234 + (t - self.begin) * (1 + 20e-6)

    def close(self) -> None:
        """Gone, as if the phone had left the network."""
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(5)

    async def _main(self) -> None:
        self.loop, self.stop = asyncio.get_running_loop(), asyncio.Event()
        self.senders: set = set()
        servers = [await asyncio.start_server(call, "127.0.0.1", 0) for call in (self._http, self._rtsp, self._echo)]
        self.port, self.rtsp_port, self.echo_port = (s.sockets[0].getsockname()[1] for s in servers)
        self._ready.set()
        await self.stop.wait()
        for task in self.senders:
            task.cancel()
        for server in servers:
            server.close()

    async def _echo(self, reader, writer) -> None:
        try:
            while True:
                question = await reader.readexactly(8)
                writer.write(question + struct.pack("!Q", int(self.clock(time.perf_counter()) * 1000)))
        except (asyncio.IncompleteReadError, OSError):
            writer.close()

    # --------------------------------------------------------------------------------------------- status, commands
    def status(self) -> list[dict]:
        sensor = lambda name: {"model": "Sensor", "data": {
            "sensor": name, "conn_type": "DIRECT", "connected": self.plugged_in, "ip": "127.0.0.1",
            "params": f"camera={name}", "port": self.rtsp_port, "protocol": "rtsp", "stream_error": False}}
        return [{"model": "Phone", "data": {"battery_level": self.battery, "battery_state": "OK", "device_id": "0",
                                            "device_name": "Test phone", "ip": "127.0.0.1", "memory": 10 ** 11,
                                            "memory_state": "OK", "time_echo_port": self.echo_port}},
                {"model": "Hardware", "data": {"version": "2.0", "module_serial": "000000"}},
                sensor("gaze"), sensor("imu"), sensor("eye_events")]

    async def _http(self, reader, writer) -> None:
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                method, path, _ = head.split(" ", 2)
                length = next((int(line.split(":")[1]) for line in head.splitlines()
                               if line.lower().startswith("content-length")), 0)
                body = json.loads(await reader.readexactly(length)) if length else {}
                result = self.status()
                if method == "POST":
                    self.requests.append((path, body))
                    result = {"id": "1", "timestamp": body.get("timestamp", 0), "recording_id": "1"}
                data = json.dumps({"message": "Success", "result": result}).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(data) + data)
        except (asyncio.IncompleteReadError, OSError):
            writer.close()

    # ------------------------------------------------------------------------------------------------- the streams
    async def _rtsp(self, reader, writer) -> None:
        kind, sending = "gaze", None
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                method, url, _ = head.split(" ", 2)
                field = {k.strip().lower(): v.strip() for k, v in (line.split(":", 1) for line in head.split("\r\n")[1:] if ":" in line)}
                kind = next((k for k in ("eye_events", "gaze", "imu") if f"camera={k}" in url), kind)
                extra, body = "", ""
                if method == "OPTIONS":
                    extra = "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER\r\n"
                elif method == "DESCRIBE":
                    body = (f"v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=neon\r\nt=0 0\r\nm=video 0 RTP/AVP 99\r\n"
                            f"a=rtpmap:99 com.pupillabs.{kind}1/90000\r\na=control:trackID=0\r\n")
                    extra = f"Content-Type: application/sdp\r\nContent-Length: {len(body)}\r\n"
                elif method == "SETUP":
                    ports = [int(p) for p in field["transport"].split("client_port=")[1].split(";")[0].split("-")]
                    extra = f"Transport: RTP/AVP;unicast;client_port={ports[0]}-{ports[1]}\r\nSession: 1\r\n"
                elif method == "PLAY":
                    sending = asyncio.create_task(self._send(kind, ports))
                    self.senders.add(sending)
                writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {field['cseq']}\r\n{extra}\r\n{body}".encode())
        except (asyncio.IncompleteReadError, OSError):
            writer.close()
        finally:
            if sending:
                sending.cancel()

    async def _send(self, kind: str, ports) -> None:
        """Sends the samples a little after their time, like the phone does."""
        # all addresses: a port on 127.0.0.1 alone could be opened a second time by the receiver on this computer
        link, _ = await self.loop.create_datagram_endpoint(asyncio.DatagramProtocol, local_addr=("0.0.0.0", 0))
        number, begin, reported = 0, time.perf_counter(), 0.0
        period, delay = {"gaze": (0.005, 0.015), "imu": (0.032, 0.008), "eye_events": (0.4, 0.015)}[kind]
        try:
            while True:
                await asyncio.sleep(0.002)
                now = time.perf_counter()
                if now - reported > 1.0:                # sender report: ties the time stamps to the clock of the phone
                    reported, t = now, self.clock(now)
                    link.sendto(struct.pack("!BBHIIIIII", 0x80, 200, 6, 1, int(t) + 2208988800, int(t % 1 * 2 ** 32),
                                            int(t * 90000) % 2 ** 32, 0, 0), ("127.0.0.1", ports[1]))
                while begin + number * period < now - delay:
                    t = begin + number * period
                    if not self.paused:
                        for stamp, data in self._packets(kind, t):
                            link.sendto(struct.pack("!BBHII", 0x80, 0x80 | 99, number % 65536,
                                                    int(self.clock(stamp) * 90000) % 2 ** 32, 1) + data, ("127.0.0.1", ports[0]))
                    number += 1
        finally:
            link.close()

    def _packets(self, kind: str, t: float) -> list[tuple[float, bytes]]:
        value = (t - self.begin) * SCALE
        if kind == "gaze":
            if self.rng.random() < self.skip:
                return []
            return [(t, struct.pack("!ffB20f", value, 600.0, 255, 3.5, *[1.0] * 6, 3.6, *[2.0] * 6, 0.3, -0.3, 10.0, 0.3, -0.3, 9.0))]
        if kind == "eye_events":
            ns = lambda x: int(self.clock(x) * 1e9)
            return [(t, struct.pack("!iqq", 4, ns(t - 0.2), ns(t))),
                    (t, struct.pack("!iqq10f", 1, ns(t - 0.3), ns(t), 1, 2, 3, 4, value, 6, 7, 8, 9, 10)),
                    (t, struct.pack("!iq", 3, ns(t - 0.3))), (t, struct.pack("!i", 5))]
        from pupil_labs.neon_recording.timeseries.imu.imu_pb2 import ImuPacket
        out = []
        for k in range(3):                              # the phone reads the motion sensor every 32 ms
            at, m = t - 0.032 * (2 - k) / 3, ImuPacket()
            m.tsNs = int((self.clock(at) + self.ahead + self.imu_clock) * 1e9)
            if not self.imu_empty:
                m.gyroData.x, m.accelData.z, m.rotVecData.w = (at - self.begin) * SCALE, 1.0, 1.0
            out.append((at, m.SerializeToString()))
        return out
