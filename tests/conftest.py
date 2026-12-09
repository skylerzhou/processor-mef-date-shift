import os
import struct
import sys

import pytest

# Make the repo root importable so `from processor...` works under pytest
# without an install step (same as PYTHONPATH=/app in the image).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from processor import mef_header  # noqa: E402
from processor.checksum import checksum  # noqa: E402

from tests.make_fixture import BLOCK_HEADER, START, make_block, make_file  # noqa: E402,F401  (one builder, also the release's sample input)

DAY = mef_header.DAY
TO_2000 = -5646                          # the days from START's date to 2000-01-01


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
