"""EEG and EMG boards through the BrainFlow library: OpenBCI, Muse, Unicorn, BrainBit and others (experimental).

BrainFlow (https://brainflow.org) talks to the board directly, without the program of its maker. It stamps the samples
with the time of this computer when they arrive.
"""
from __future__ import annotations

import difflib
import re
from types import SimpleNamespace

from .. import clock
from ..stream import StreamSpec
from ..system import install_command
from .base import NotReady, Source, own_labels

SILENT_S = 5.0              # without a sample for this long the board is lost


def library() -> SimpleNamespace:
    """The parts of BrainFlow that are used here, or a clear message."""
    try:
        from brainflow.board_shim import BoardIds, BoardShim, BrainFlowInputParams
    except ImportError:
        raise NotReady(f"The package brainflow is missing. Install it with: {install_command('brainflow')}") from None
    BoardShim.disable_board_logger()
    return SimpleNamespace(boards=BoardIds.__members__, Board=BoardShim, Params=BrainFlowInputParams)


def board_number(boards, name: str) -> int:
    """The number of a board from its name; "Cyton" and "CYTON_BOARD" mean the same."""
    wanted = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")
    for option in (wanted, wanted + "_BOARD"):
        if option in boards:
            return int(boards[option])
    close = difflib.get_close_matches(wanted + "_BOARD", boards, 3, 0.5) if wanted else []
    close = close or ["CYTON_BOARD", "GANGLION_NATIVE_BOARD", "MUSE_2_BOARD", "UNICORN_BOARD"]
    raise NotReady((f"BrainFlow has no board {name.strip()!r}. " if wanted else "Choose the board. ")
                   + f"Examples: {', '.join(close)}.")


def fill(params, address: str):
    """Puts the address into the right field: a serial port, a Bluetooth address, an IP address or a device name."""
    address = address.strip()
    network = re.fullmatch(r"(\d+\.\d+\.\d+\.\d+)?(?::(\d+))?", address)
    if re.fullmatch(r"(?i)com\d+|/dev/.+", address):
        params.serial_port = address
    elif re.fullmatch(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", address):
        params.mac_address = address
    elif network:
        params.ip_address, params.ip_port = network[1] or "", int(network[2] or 0)
    else:
        params.serial_number = address
    return params


class BrainFlowSource(Source):
    """The EEG or EMG channels of one board."""

    def connection(self) -> None:
        flow = library()
        number = board_number(flow.boards, self.settings.board)
        name = next(key for key, value in flow.boards.items() if int(value) == number)
        rows, labels = self._channels(flow.Board, number, name)
        labels, remark = own_labels(labels, self.settings.channels)
        spec = StreamSpec(self.slot, self.slot.upper(), name, labels, ["µV"] * len(labels),
                          float(flow.Board.get_sampling_rate(number)), "grid",
                          device={"connection": "BrainFlow", "board": name})
        stamps = flow.Board.get_timestamp_channel(number)
        board = flow.Board(number, fill(flow.Params(), self.settings.address))
        try:
            try:
                board.prepare_session()
                board.start_stream()
            except Exception as problem:
                raise NotReady(f"{name} does not answer ({problem}). Switch it on, check the port or address, and close "
                               "other programs that use it.") from None
            feed = self.open(spec)
            self.warn(remark)
            seen, asked = clock.now(), -1e9
            while not self.stopping.wait(0.02):
                data, now = board.get_board_data(), clock.now()
                if now - asked > 2.0:                   # the stamps are wall-clock times
                    asked = now
                    feed.offset(-clock.unix_minus_host(), 1e-4)
                if data.shape[1]:
                    seen = now
                    feed.push(data[stamps], data[rows].T, None, now)
                    self.say("on", f"Receiving {name}")
                elif now - seen > SILENT_S:
                    raise NotReady(f"{name} is connected but sends no data. Switch it off and on again.")
        finally:
            for end in (board.stop_stream, board.release_session):
                try:
                    end()
                except Exception:                       # the board may be gone already
                    pass

    def _channels(self, board, number: int, name: str) -> tuple[list[int], list[str]]:
        """The rows of the data that belong to this sensor, and their names."""
        def ask(question):
            try:
                return list(question(number))
            except Exception:                           # BrainFlow's answer when a board has nothing of this kind
                return []
        rows = ask(board.get_eeg_channels if self.slot == "eeg" else board.get_emg_channels) or ask(board.get_exg_channels)
        if not rows:
            raise NotReady(f"{name} has no {self.slot.upper()} channels.")
        labels = ask(board.get_eeg_names) if self.slot == "eeg" else []
        if len(labels) != len(rows):
            labels = [f"{self.slot.upper()} {k + 1}" for k in range(len(rows))]
        return rows, labels
