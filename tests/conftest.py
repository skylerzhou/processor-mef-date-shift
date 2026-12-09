import os
import struct
import sys

import pytest

# Make the repo root importable so `from processor...` works under pytest
# without an install step (same as PYTHONPATH=/app in the image).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from processor import mef_header  # noqa: E402
from processor.checksum import checksum  # noqa: E402

DAY = mef_header.DAY
START = 1_434_533_400_000_000          # 2015-06-17 09:30:00 UTC. Made up for the tests, not taken from a recording
TO_2000 = -5646                          # the days from START's date to 2000-01-01
BLOCK_SECONDS = 10
BLOCK_HEADER = 287


def make_block(time: int, number: int) -> bytes:
    """One data block with a right checksum: the 287-byte block header, then made-up compressed samples."""
    samples = bytes((number * 31 + i * 7) % 251 for i in range(40 + 13 * number))
    rest_of_header = bytes((number + i) % 256 for i in range(BLOCK_HEADER - 16))
    body = struct.pack("<IQ", len(samples), time) + rest_of_header + samples
    return struct.pack("<I", checksum(body)) + body


def make_file(start: int = START, end: "int | None" = None, hz: float = 512.0, blocks: int = 6,
              version: tuple = (2, 1), encrypted: int = 0, padding: bytes = b"") -> bytes:
    """A whole MEF 2 file, as small as one can be: header, blocks, block index, discontinuity table.

    The blocks are 10 seconds apart, with an hour's gap before block 3. `end` is the header's end
    time: the end of the last block unless given. `padding` goes after the discontinuity table.
    """
    times = [start + (n * BLOCK_SECONDS + (3600 if n >= 3 else 0)) * 1_000_000 for n in range(blocks)]
    data, index = b"", b""
    for n, time in enumerate(times):
        index += struct.pack("<QQQ", time, mef_header.HEADER_LENGTH + len(data), n * 5120)
        data += make_block(time, n)
    index_at = mef_header.HEADER_LENGTH + len(data)
    gaps = [n for n in (0, 3) if n < blocks]
    table = b"".join(struct.pack("<Q", n) for n in gaps)

    header = bytearray(mef_header.HEADER_LENGTH)
    header[161], header[163], header[164], header[165] = encrypted, 1, version[0], version[1]
    struct.pack_into("<q", header, 368, blocks * 5120)
    last = times[-1] + BLOCK_SECONDS * 1_000_000 if times else start
    struct.pack_into("<qq", header, 408, start, last if end is None else end)
    struct.pack_into("<d", header, 424, hz)
    struct.pack_into("<QQH", header, 816, index_at if blocks else 0, blocks, BLOCK_HEADER)
    struct.pack_into("<QQ", header, 840, index_at + len(index) if gaps else 0, len(gaps))
    struct.pack_into("<I", header, 1020, checksum(header[:1020]))
    return bytes(header) + data + index + table + padding


def make_header(**settings) -> bytes:
    """The header of make_file(**settings)."""
    return make_file(**settings)[:mef_header.HEADER_LENGTH]


def with_header_checksum(data: bytes) -> bytes:
    """The file with its header's checksum made right again, after a test changed a header byte."""
    return data[:1020] + struct.pack("<I", checksum(data[:1020])) + data[1024:]


def parts(data: bytes) -> dict:
    """What a test file holds, read back: its times, where things are, and each block's bytes."""
    index_at, blocks = struct.unpack_from("<QQ", data, 816)
    table_at, entries = struct.unpack_from("<QQ", data, 840)
    index = [struct.unpack_from("<QQQ", data, index_at + 24 * n) for n in range(blocks)]
    ends = [entry[1] for entry in index[1:]] + [index_at]
    block_bytes = [data[entry[1]:end] for entry, end in zip(index, ends)]
    return {
        "start": struct.unpack_from("<q", data, 408)[0], "end": struct.unpack_from("<q", data, 416)[0],
        "index_at": index_at, "index": index, "blocks": block_bytes,
        "index_times": [entry[0] for entry in index],
        "block_times": [struct.unpack_from("<Q", b, 8)[0] for b in block_bytes],
        "samples": [b[BLOCK_HEADER:] for b in block_bytes],
        "block_checksums_right": [struct.unpack_from("<I", b)[0] == checksum(b[4:]) for b in block_bytes],
        "table": data[table_at:table_at + 8 * entries] if entries else b"",
    }


@pytest.fixture
def dirs(tmp_path):
    """(INPUT_DIR, OUTPUT_DIR), both there and empty."""
    input_dir, output_dir = tmp_path / "input", tmp_path / "output"
    input_dir.mkdir(), output_dir.mkdir()
    return input_dir, output_dir


def stage(input_dir, relative: str, data: "bytes | None" = None):
    """Write a test MEF file into INPUT_DIR at that path. Returns it."""
    path = input_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_file() if data is None else data)
    return path
