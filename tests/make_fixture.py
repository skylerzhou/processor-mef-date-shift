"""Write a small synthetic MEF 2 file, for the tests and for the release's sample run.

    python tests/make_fixture.py <folder>

writes <folder>/primary/sub-EX01/ses-postimplant/ieeg/EEG EX1-Ref.mef, laid out as the app
reads INPUT_DIR: the subject and the session are in the path, so the app's defaults work.
Pennsieve runs this for a release (the `review` block of app.yml) and then runs the app on
what it wrote.

Everything in the file is made up: no recording was used. Standard library only.
"""

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))      # the repository root, for `processor`

from processor.checksum import checksum  # noqa: E402

HEADER_LENGTH = 1024
BLOCK_HEADER = 287
BLOCK_SECONDS = 10
START = 1_434_533_400_000_000          # 2015-06-17 09:30:00 UTC. Made up, not taken from a recording
FIXTURE_PATH = "primary/sub-EX01/ses-postimplant/ieeg/EEG EX1-Ref.mef"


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
        index += struct.pack("<QQQ", time, HEADER_LENGTH + len(data), n * 5120)
        data += make_block(time, n)
    index_at = HEADER_LENGTH + len(data)
    gaps = [n for n in (0, 3) if n < blocks]
    table = b"".join(struct.pack("<Q", n) for n in gaps)

    header = bytearray(HEADER_LENGTH)
    header[161], header[163], header[164], header[165] = encrypted, 1, version[0], version[1]
    struct.pack_into("<q", header, 368, blocks * 5120)
    last = times[-1] + BLOCK_SECONDS * 1_000_000 if times else start
    struct.pack_into("<qq", header, 408, start, last if end is None else end)
    struct.pack_into("<d", header, 424, hz)
    struct.pack_into("<QQH", header, 816, index_at if blocks else 0, blocks, BLOCK_HEADER)
    struct.pack_into("<QQ", header, 840, index_at + len(index) if gaps else 0, len(gaps))
    struct.pack_into("<I", header, 1020, checksum(header[:1020]))
    return bytes(header) + data + index + table + padding


def main(argv: list) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    target = Path(argv[1]) / FIXTURE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(make_file(blocks=24))
    print(f"wrote {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
