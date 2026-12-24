"""The biosignalsplux and BrainFlow connections, with stand-ins for the two device libraries."""
import enum
import tempfile
import time
import types
import unittest
from unittest import mock

import numpy as np

from openbiorecorder import Rig, Study, clock, load
from openbiorecorder.sources import NotReady, brainflow, plux
from tests.helpers import until


class DeviceTest(unittest.TestCase):
    def use(self, slot: str, modules: dict, **sensor) -> Rig:
        """A rig with one sensor, while the given modules stand in for a device library."""
        patch = mock.patch.dict("sys.modules", modules)
        patch.start()
        self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.rig = Rig(Study.from_dict({slot: {"use": True, **sensor},
                                        "recording": {"folder": folder.name, "lsl_markers": False}}))
        self.addCleanup(self.rig.close)
        self.rig.connect()
        return self.rig

    def record(self, seconds: float):
        self.assertTrue(self.rig.wait_ready(10), self.rig.status()["log"])
        self.rig.start("P1")
        time.sleep(seconds)
        return load(self.rig.stop())

    def message(self, slot: str) -> str:
        return self.rig.sources[slot].message


# ------------------------------------------------------------------------------------------------- biosignalsplux
class Hub:
    """Settings of the stand-in hub and what the program asked it to do."""

    def __init__(self, lose=(), silent_after=None):
        self.lose, self.silent_after, self.there = set(lose), silent_after, True
        self.calls, self.begin = [], 0.0

    def module(self) -> types.ModuleType:
        hub = self

        class SignalsDev:                               # like the library of PLUX: the device is opened in __new__
            def __new__(cls, address):
                if not hub.there:
                    raise RuntimeError("The device could not be found.")
                hub.calls.append(("open", address))
                return object.__new__(cls)

            def setTimeout(self, milliseconds):
                self.wait = milliseconds / 1000.0

            def start(self, rate, ports, bits):
                hub.calls.append(("start", rate, ports, bits))
                self.rate, self.ports = rate, ports

            def loop(self):
                hub.begin, number, heard = clock.now(), 0, clock.now()
                while True:
                    time.sleep(0.004)
                    while number < (clock.now() - hub.begin) * self.rate and number != hub.silent_after:
                        if number not in hub.lose:
                            heard = clock.now()
                            if self.onRawFrame(number, tuple((number * p) % 65536 for p in self.ports)):
                                return
                        number += 1
                    if clock.now() - heard > self.wait:
                        heard = clock.now()
                        if self.onTimeout():
                            return

            def stop(self):
                hub.calls.append(("stop",))

            def close(self):
                hub.calls.append(("close",))

        class BaseDev:
            @staticmethod
            def findDevices(domain=""):
                return (("BTH00:00:00:00:00:01", "biosignalsplux"),) if hub.there else ()

        module = types.ModuleType("plux")
        module.SignalsDev, module.BaseDev = SignalsDev, BaseDev
        return module


class BiosignalsPlux(DeviceTest):
    def test_records_every_frame_and_counts_the_lost_ones(self):
        hub = Hub(lose=[*range(1500, 1520), 2000])
        self.use("emg", {"plux": hub.module()}, device="plux", address="00:07:80:00:00:00", channels=["A", "B", "C"])
        session = self.record(2.5)
        raw, timing = session.stream("emg").raw, session.stream("emg").timing
        self.assertEqual(hub.calls[:2], [("open", "00:07:80:00:00:00"), ("start", 1000, [1, 2, 3], 16)])
        np.testing.assert_array_equal(raw["B"], (raw["counter"] * 2) % 65536)
        missing = set(range(int(raw["counter"].iloc[0]), int(raw["counter"].iloc[-1]))) - set(raw["counter"].astype(int))
        self.assertEqual(missing, hub.lose)
        self.assertEqual(timing.lost, 21)
        error = session.stream("emg").times + session.start_host - hub.begin - session.stream("emg").rows["counter"] / 1000.0
        self.assertLess(np.abs(1000.0 * error).max(), 5.0)

    def test_finds_the_hub_and_connects_again_after_silence(self):
        hub = Hub(silent_after=400)
        with mock.patch.object(plux, "SILENT_S", 0.6), mock.patch.object(plux.PluxSource, "retry_s", 0.1):
            self.use("emg", {"plux": hub.module()}, device="plux")
            self.assertTrue(until(lambda: hub.calls.count(("open", "BTH00:00:00:00:00:01")) >= 2, 6))
        self.assertEqual(hub.calls[2:4], [("stop",), ("close",)])
        self.assertEqual(hub.calls[1], ("start", 1000, [1, 2, 3, 4], 16))

    def test_messages(self):
        hub = Hub()
        hub.there = False
        self.use("emg", {"plux": hub.module()}, device="plux")
        self.assertTrue(until(lambda: "No hub was found" in self.message("emg")))
        self.rig.study.emg.address = "00:07:80:00:00:00"
        self.rig.connect()
        self.assertTrue(until(lambda: "does not answer (The device could not be found.)" in self.message("emg")))
        for wrong in (None, types.ModuleType("plux")):          # missing, or the unrelated package of the same name
            with mock.patch.dict("sys.modules", {"plux": wrong}), self.assertRaisesRegex(NotReady, "Copy its file"):
                plux.library()


# ------------------------------------------------------------------------------------------------------ BrainFlow
def brainflow_modules(silent=False, there=True) -> dict:
    class BoardIds(enum.IntEnum):
        SYNTHETIC_BOARD = -1
        CYTON_BOARD = 0
        CALLIBRI_EMG_BOARD = 10
        MUSE_2_BOARD = 38

    def need(names):
        def ask(board_id):
            if board_id not in names:
                raise RuntimeError("UNSUPPORTED_BOARD_ERROR")
            return names[board_id]
        return staticmethod(ask)

    class BoardShim:
        made = []
        get_eeg_channels = need({0: [1, 2, 3], 38: [1, 2, 3]})
        get_emg_channels = need({0: [1, 2, 3], 10: [1]})
        get_exg_channels = need({0: [1, 2, 3], 10: [1], 38: [1, 2, 3]})
        get_eeg_names = need({0: ["Fp1", "Fp2", "C3"]})
        get_sampling_rate = staticmethod(lambda board_id: 250)
        get_timestamp_channel = staticmethod(lambda board_id: 4)
        disable_board_logger = staticmethod(lambda: None)

        def __init__(self, board_id, params):
            self.id, self.params, self.sent, self.calls = board_id, params, 0, []
            BoardShim.made.append(self)

        def prepare_session(self):
            if not there:
                raise RuntimeError("UNABLE_TO_OPEN_PORT_ERROR")

        def start_stream(self):
            self.begin = clock.now()

        def get_board_data(self):
            n = 0 if silent else int((clock.now() - self.begin) * 250)
            k = np.arange(self.sent, max(n, self.sent))
            self.sent = max(n, self.sent)
            time_of = time.time() - clock.now() + self.begin + k / 250.0
            return np.vstack([k % 256, k + 0.25, -k / 8.0, k * 0.0 + 1e-3, time_of])

        def stop_stream(self):
            self.calls.append("stop")

        def release_session(self):
            self.calls.append("release")

    class BrainFlowInputParams:
        serial_port = mac_address = ip_address = serial_number = ""
        ip_port = 0

    module = types.ModuleType("brainflow.board_shim")
    module.BoardIds, module.BoardShim, module.BrainFlowInputParams = BoardIds, BoardShim, BrainFlowInputParams
    return {"brainflow": types.ModuleType("brainflow"), "brainflow.board_shim": module}


class BrainFlow(DeviceTest):
    def test_records_the_channels_of_the_board(self):
        modules = brainflow_modules()
        self.use("eeg", modules, device="brainflow", board="Cyton", address="COM3")
        session = self.record(2.0)
        table, stream = session["eeg"], session.stream("eeg")
        self.assertEqual(stream.spec.channels, ["Fp1", "Fp2", "C3"])
        self.assertEqual((stream.units, stream.spec.rate, stream.timing.lost), (["µV"] * 3, 250.0, 0))
        np.testing.assert_allclose(np.diff(table["Fp1"]), 1.0)
        np.testing.assert_allclose(table["Fp2"], -(table["Fp1"] - 0.25) / 8.0)
        board = modules["brainflow.board_shim"].BoardShim.made[0]
        self.assertEqual(board.params.serial_port, "COM3")
        error = table["time_s"] + session.start_host - board.begin - (table["Fp1"] - 0.25) / 250.0
        self.assertLess(np.abs(1000.0 * error).max(), 3.0)
        self.rig.close()
        self.assertEqual(board.calls, ["stop", "release"])

    def test_emg_with_own_names(self):
        self.use("emg", brainflow_modules(), device="brainflow", board="CYTON_BOARD", channels=["Flexor", "Extensor", "Biceps"])
        self.assertTrue(self.rig.wait_ready(5))
        self.assertEqual(self.rig.feeds["emg"].spec.channels, ["Flexor", "Extensor", "Biceps"])

    def test_messages(self):
        self.use("eeg", brainflow_modules(there=False), device="brainflow", board="Citon")
        self.assertTrue(until(lambda: "no board 'Citon'. Examples: CYTON_BOARD" in self.message("eeg")))
        for board, text in (("", "Choose the board"), ("CALLIBRI_EMG_BOARD", "answer"), ("cyton board", "CYTON_BOARD does not answer")):
            self.rig.study.eeg.board = board
            self.rig.connect()
            self.assertTrue(until(lambda: text in self.message("eeg")), (board, self.message("eeg")))
        with mock.patch.dict("sys.modules", {"brainflow.board_shim": None}), self.assertRaisesRegex(NotReady, "pip install"):
            brainflow.library()

    def test_silent_board(self):
        with mock.patch.object(brainflow, "SILENT_S", 0.3):
            self.use("eeg", brainflow_modules(silent=True), device="brainflow", board="Cyton")
            self.assertTrue(until(lambda: "sends no data" in self.message("eeg")))

    def test_address(self):
        for address, field, value in (("COM12", "serial_port", "COM12"), ("/dev/ttyUSB0", "serial_port", "/dev/ttyUSB0"),
                                      ("00:55:da:b0:00:01", "mac_address", "00:55:da:b0:00:01"),
                                      ("192.168.4.1:6789", "ip_address", "192.168.4.1"), (":6789", "ip_port", 6789),
                                      ("192.168.4.1:6789", "ip_port", 6789), ("Muse-1234", "serial_number", "Muse-1234")):
            params = types.SimpleNamespace(serial_port="", mac_address="", ip_address="", ip_port=0, serial_number="")
            self.assertEqual(getattr(brainflow.fill(params, address), field), value)
        empty = types.SimpleNamespace(serial_port="", mac_address="", ip_address="", ip_port=0, serial_number="")
        self.assertEqual(vars(brainflow.fill(empty, " ")), {"serial_port": "", "mac_address": "", "ip_address": "", "ip_port": 0,
                                                            "serial_number": ""})


if __name__ == "__main__":
    unittest.main()
