import os
import struct
import sys

import pytest

# Make the repo root importable so `from processor...` works under pytest
# without an install step (same as PYTHONPATH=/app in the image).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from processor import mef_header  # noqa: E402

DAY = mef_header.DAY
START = 1_434_533_400_000_000          # 2015-06-17 09:30:00 UTC. Made up for the tests, not taken from a recording
TO_2000 = -5646                          # the days from START's date to 2000-01-01
END = START + 3 * DAY + 123_456


def make_header(start: int = START, end: int = END, hz: float = 512.0, version: tuple = (2, 1),
                encrypted: int = 0) -> bytes:
    """A MEF 2 header with nothing in it but what the processor reads, and a right checksum."""
    header = bytearray(mef_header.HEADER_LENGTH)
    header[161], header[163], header[164], header[165] = encrypted, 1, version[0], version[1]
    struct.pack_into("<qq", header, 408, start, end)
    struct.pack_into("<d", header, 424, hz)
    struct.pack_into("<I", header, 1020, mef_header.checksum(header[:1020]))
    return bytes(header)


# What follows the header in a test file. It holds the start time, as a real file's first block does.
BODY = struct.pack("<IIQ", 0xABCD1234, 40, START) + bytes(range(256)) * 3


@pytest.fixture
def dirs(tmp_path):
    """(INPUT_DIR, OUTPUT_DIR), both there and empty."""
    input_dir, output_dir = tmp_path / "input", tmp_path / "output"
    input_dir.mkdir(), output_dir.mkdir()
    return input_dir, output_dir


def stage(input_dir, relative: str, header: bytes = None, body: bytes = BODY):
    """Write a test MEF file into INPUT_DIR at that path. Returns it."""
    path = input_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((make_header() if header is None else header) + body)
    return path
