"""Writes XDF, the file format of the Lab Streaming Layer. EEGLAB, MNE (mnelab), FieldTrip and pyxdf open it.

The format: https://github.com/sccn/xdf/wiki/Specifications
"""
from __future__ import annotations

import struct
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

BOUNDARY = bytes.fromhex("43A546DCCBF5410FB30ED5467383CBE4")
ROWS_PER_CHUNK = 50000


def _length(n: int) -> bytes:
    return b"\x01" + struct.pack("<B", n) if n < 256 else b"\x04" + struct.pack("<I", n) if n < 2 ** 32 \
        else b"\x08" + struct.pack("<Q", n)


class XdfWriter:
    """One XDF file; the streams are added one after the other."""

    def __init__(self, path):
        self.file = open(Path(path), "wb")
        self.file.write(b"XDF:")
        self._chunk(1, b'<?xml version="1.0"?><info><version>1.0</version></info>')
        self.streams = 0

    def __enter__(self) -> "XdfWriter":
        return self

    def __exit__(self, *_) -> None:
        self.file.close()

    def _chunk(self, tag: int, content: bytes) -> None:
        self.file.write(_length(len(content) + 2) + struct.pack("<H", tag) + content)

    def add(self, name: str, kind: str, times, values, channels, units, rate: float = 0.0, extra: str = "") -> None:
        """A stream of numbers (samples x channels) or of texts (a list of strings), with times in seconds."""
        self.streams += 1
        number = struct.pack("<I", self.streams)
        times = np.asarray(times, "<f8")
        text = len(values) > 0 and isinstance(values[0], str)
        layout = "string" if text or kind == "Markers" else "float32"
        labels = "".join(f"<channel><label>{escape(c)}</label><unit>{escape(u)}</unit><type>{escape(kind)}</type></channel>"
                         for c, u in zip(channels, units))
        self._chunk(2, number + (
            '<?xml version="1.0"?><info>'
            f"<name>{escape(name)}</name><type>{escape(kind)}</type><channel_count>{len(channels)}</channel_count>"
            f"<nominal_srate>{rate:.10g}</nominal_srate><channel_format>{layout}</channel_format>"
            f"<source_id>openbiorecorder-{self.streams}</source_id><version>1.1</version><created_at>0</created_at>"
            f"<desc><channels>{labels}</channels>{extra}</desc></info>").encode("utf-8"))
        first, last = (float(times[0]), float(times[-1])) if len(times) else (0.0, 0.0)
        for t in (first, last):                         # all streams are on one clock already
            self._chunk(4, number + struct.pack("<dd", t, 0.0))
        for a in range(0, len(times), ROWS_PER_CHUNK):
            part = slice(a, a + ROWS_PER_CHUNK)
            if layout == "string":
                rows = b"".join(b"\x08" + struct.pack("<d", t) + _length(len(v)) + v
                                for t, v in zip(times[part], (str(v).encode("utf-8") for v in values[part])))
            else:
                block = np.asarray(values[part], "<f4").reshape(-1, len(channels))
                table = np.empty(len(block), dtype=[("size", "u1"), ("t", "<f8"), ("v", "<f4", (len(channels),))])
                table["size"], table["t"], table["v"] = 8, times[part], block
                rows = table.tobytes()
            self._chunk(3, number + _length(len(times[part])) + rows)
            self._chunk(5, BOUNDARY)
        self._chunk(6, number + (f'<?xml version="1.0"?><info><first_timestamp>{first:.9f}</first_timestamp>'
                                 f"<last_timestamp>{last:.9f}</last_timestamp><sample_count>{len(times)}</sample_count>"
                                 f"<clock_offsets><offset><time>{first:.9f}</time><value>0</value></offset>"
                                 f"<offset><time>{last:.9f}</time><value>0</value></offset></clock_offsets></info>"
                                 ).encode("utf-8"))
