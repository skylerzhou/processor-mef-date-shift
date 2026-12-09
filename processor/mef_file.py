"""The rest of a MEF 2 file: its data blocks and its block index, which hold the recording's times too.

Every number is little-endian. A time is uUTC: microseconds since 1970-01-01 00:00 UTC.

  the header, bytes 0-1023 (see mef_header.py), which says where the rest is:
    816-823    where the block index starts in the file
    824-831    number of blocks
    832-833    length of a block's header: 287
    840-847    where the discontinuity table starts in the file
    848-855    number of entries in it

  the blocks, from byte 1024, one after the other. In each:
    0-3        checksum of the rest of the block
    4-7        number of bytes of compressed samples, which follow the 287-byte block header
    8-15       time of the block's first sample
    16-286     the rest of the block header

  the block index, 24 bytes per block
    0-7        the block's time, the same as in the block
    8-15       where the block starts in the file
    16-23      the number of its first sample

The discontinuity table has 8 bytes per entry: the number of a block that
follows a gap. It holds no time.

A shifted copy has the header's two times, every block's time and every index
entry's time moved by the same whole number of days, and the checksums of the
header and of every block made to fit. The samples are not decoded: they are
copied as they are.

Three steps, in this order:
  check       before anything is written: is this a file whose times can all be shifted correctly?
  shift_rest  writes everything after the header into the copy, shifted
  verify      reads the finished copy against the recording, byte by byte

The layout and the checks are those of pennsieve-curate's timeseries/mef.py, which
follow MefHeader2.java and RED.java in Pennsieve/mef2streamer. The code is copied,
not shared: a fix in one has to be made in the other.
"""

import array
import os
import struct
import sys
from typing import BinaryIO

from processor import mef_header
from processor.checksum import change_for_time, checksum
from processor.mef_header import DAY, HEADER_LENGTH, LATEST, MefError

BLOCK_HEADER = 287
BLOCK_START = struct.Struct("<IIQ")        # a block's first 16 bytes: checksum, compressed bytes, time
INDEX_ENTRY = 24
DISCONTINUITY_ENTRY = 8
CHUNK = 4 * 1024 * 1024                    # how many bytes of blocks are read and written at a time
# Bytes after the blocks that are neither the index nor the discontinuity table. A file may have some, as
# padding. They are copied as they are, after a look for a time in them, so there must not be many.
MOST_OTHER_BYTES = 1024 * 1024
# Any 8 bytes there that read as a time from 1990 to 2100 stop the file from being shifted, whether
# or not the time is inside the recording: a date the file was written on is a real date too.
ANY_TIME = (631_152_000_000_000, 4_102_444_800_000_000)
# verify recomputes the checksum of the first block, the last, and this many spread evenly between.
# Recomputing one reads every byte of the block in Python, so all of a large file's would take minutes.
CHECKSUMS_RECOMPUTED = 64


def _size(file: BinaryIO) -> int:
    return file.seek(0, os.SEEK_END)


def _read(file: BinaryIO, count: int, what: str) -> bytes:
    data = file.read(count)
    if len(data) != count:
        raise MefError(f"the file ends inside {what}. Is the file whole?")
    return data


def _numbers(data: bytes) -> array.array:
    """Little-endian 8-byte numbers, as an array."""
    numbers = array.array("Q")
    if numbers.itemsize != 8:           # no platform Python runs on, but a wrong size must not pass
        raise MefError("this Python has no 8-byte array type")
    numbers.frombytes(data)
    if sys.byteorder == "big":
        numbers.byteswap()
    return numbers


def _as_bytes(numbers: array.array) -> bytes:
    if sys.byteorder == "big":
        numbers = array.array("Q", numbers)
        numbers.byteswap()
    return numbers.tobytes()


def layout(header: bytes, size: int) -> tuple:
    """(where the index starts, the number of blocks, where the discontinuity table starts, its entries).

    Raises MefError for a header whose index is not inside the file, or whose block headers are
    not the length this module reads. mef_header.check has to have passed.
    """
    index_at, blocks, block_header = struct.unpack_from("<QQH", header, 816)
    table_at, entries = struct.unpack_from("<QQ", header, 840)
    if block_header != BLOCK_HEADER:
        raise MefError(f"its header says block headers of {block_header} bytes, and only {BLOCK_HEADER} is read")
    if blocks and not HEADER_LENGTH <= index_at <= size - INDEX_ENTRY * blocks:
        raise MefError(f"its header puts {blocks} index entries at byte {index_at}, outside its {size} bytes. "
                       "Is the file whole?")
    return index_at, blocks, table_at, entries


def _whole_block(file: BinaryIO, number: int, at: int, time: int) -> int:
    """Read one block and check it against its index entry and its own checksum. Returns where it ends."""
    file.seek(at)
    start = _read(file, BLOCK_START.size, f"block {number}")
    stored, compressed, block_time = BLOCK_START.unpack(start)
    if block_time != time:
        raise MefError(f"block {number} and its index entry don't have the same time")
    rest = _read(file, BLOCK_HEADER - BLOCK_START.size + compressed, f"block {number}")
    if stored != checksum(start[4:] + rest):
        raise MefError(f"the checksum of block {number} is not the one its bytes give, so a new one would "
                       "not be right either")
    return at + BLOCK_HEADER + compressed


def _a_time_in(data: bytes, span: tuple, skip: tuple = ()) -> "int | None":
    """Where in `data` 8 bytes read as a time from span[0] to span[1], or None. Places in `skip` are not looked at."""
    first, last = span
    for at in range(len(data) - 7):
        if at not in skip and first <= int.from_bytes(data[at:at + 8], "little") <= last:
            return at
    return None


def _span(header: bytes, first_block: int, last_block: int) -> tuple:
    """The times that would be a time of this recording: from a day before it starts to a day after it ends."""
    start, end = mef_header.start_time(header), mef_header.end_time(header)
    return min(start, first_block) - DAY, max(start, end, last_block) + DAY


def _tail(file: BinaryIO, header: bytes, size: int, blocks_end: int, span: tuple) -> tuple:
    """(the bytes after the blocks, where the index is in them).

    Those bytes are the index, the discontinuity table, and whatever else the file has there.
    Raises MefError when the two are not where the header says, or when a time of the recording
    is anywhere but in the index: that time would stay in the copy.
    """
    index_at, blocks, table_at, entries = layout(header, size)
    index_end = index_at + INDEX_ENTRY * blocks
    table_end = table_at + DISCONTINUITY_ENTRY * entries
    if blocks and index_at < blocks_end:
        raise MefError("its index starts before its last block ends")
    if entries and table_end > size:
        raise MefError(f"its header puts {entries} discontinuity entries at byte {table_at}, outside its "
                       f"{size} bytes. Is the file whole?")
    if entries and not (blocks_end <= table_at and (table_end <= index_at or index_end <= table_at)):
        raise MefError("its discontinuity table is not after its blocks, or it overlaps its index")
    other = size - blocks_end - INDEX_ENTRY * blocks - DISCONTINUITY_ENTRY * entries
    if other > MOST_OTHER_BYTES:
        raise MefError(f"{other} bytes after its blocks are neither its index nor its discontinuity table, "
                       f"and at most {MOST_OTHER_BYTES} are searched for a time")
    file.seek(blocks_end)
    tail = _read(file, size - blocks_end, "what follows its blocks")
    index = (index_at - blocks_end, index_end - blocks_end) if blocks else (0, 0)
    table = (table_at - blocks_end, table_end - blocks_end) if entries else (0, 0)
    first, last = span
    if any(first <= number <= last for number in _numbers(tail[table[0]:table[1]])):
        raise MefError("its discontinuity table holds a time of the recording")
    known = sorted([index, table])
    for start, end in zip((0, known[0][1], known[1][1]), (known[0][0], known[1][0], len(tail))):
        at = _a_time_in(tail[start:end], (min(first, ANY_TIME[0]), max(last, ANY_TIME[1])))
        if at is not None:
            raise MefError(f"8 bytes that read as a time are at byte {blocks_end + start + at}, outside its "
                           "header, its blocks and its index. They would stay in the copy")
    return tail, index


def _ends(source: BinaryIO, index_at: int, blocks: int) -> tuple:
    """The first and the last index entry, each as (time, where the block starts)."""
    source.seek(index_at)
    first_time, first_at, _ = struct.unpack("<QQQ", _read(source, INDEX_ENTRY, "its index"))
    source.seek(index_at + INDEX_ENTRY * (blocks - 1))
    last_time, last_at, _ = struct.unpack("<QQQ", _read(source, INDEX_ENTRY, "its index"))
    if first_at != HEADER_LENGTH:
        raise MefError(f"its first block is at byte {first_at}, not right after the header")
    if not HEADER_LENGTH <= last_at < index_at:
        raise MefError(f"its index puts its last block at byte {last_at}, not between the header and the index")
    return (first_time, first_at), (last_time, last_at)


# --- before anything is written ------------------------------------------------------------------------

def check(source: BinaryIO, header: bytes) -> None:
    """Raise MefError when this file's times can't all be shifted correctly.

    It reads the first and the last block, their two index entries, and the bytes after the
    blocks other than the index. It checks those two blocks against their index entries and
    their own checksums, and that nothing reads as a time in the header outside its two time
    fields, or after the blocks outside the index. shift_rest checks every block against its
    index entry. mef_header.check has to have passed.
    """
    size = _size(source)
    index_at, blocks, _, _ = layout(header, size)
    if not blocks:
        span = _span(header, LATEST, 0)
        blocks_end = HEADER_LENGTH
    else:
        (first_time, first_at), (last_time, last_at) = _ends(source, index_at, blocks)
        _whole_block(source, 0, first_at, first_time)
        blocks_end = _whole_block(source, blocks - 1, last_at, last_time)
        span = _span(header, first_time, last_time)
    at = _a_time_in(header[:HEADER_LENGTH], span, skip=(mef_header.START_AT, mef_header.END_AT))
    if at is not None:
        raise MefError(f"a time of the recording is at byte {at} of its header, outside its start and end "
                       "time. It would stay in the copy")
    _tail(source, header, size, blocks_end, span)


# --- the copy ----------------------------------------------------------------------------------------

def _moved(time: int, move: int) -> int:
    if not 0 < time + move < LATEST:
        raise MefError("a shifted time would be before 1970, or too late for the file to hold")
    return time + move


def _shift_block(data: bytearray, at: int, number: int, time: int, compressed: int, move: int) -> None:
    """Move the time of the block that starts at `at` in `data`, and make its checksum fit.

    `time` and `compressed` are what the index says the block's time and its number of
    compressed bytes are. Raises MefError when the block says otherwise.
    """
    if compressed < 0 or at < 0 or at + BLOCK_START.size > len(data):
        raise MefError(f"block {number} is shorter than a block header in its index")
    stored, block_compressed, block_time = BLOCK_START.unpack_from(data, at)
    if block_time != time or block_compressed != compressed:
        raise MefError(f"block {number} and its index entry don't have the same time and length")
    change = change_for_time(time, time + move, BLOCK_HEADER - BLOCK_START.size + compressed)
    BLOCK_START.pack_into(data, at, stored ^ change, compressed, time + move)


def shift_rest(source: BinaryIO, copy: BinaryIO, header: bytes, days: int) -> int:
    """Write everything after the header into `copy`, every time in it moved by `days`. Returns the number of blocks.

    `copy` already holds the shifted header and is written from there to its end, in order.
    Each block is checked against the index on the way: its time has to be its index entry's,
    and it has to end where the index says the next block starts (the last block: before the
    index). Raises MefError at the first that is not, or when a moved time is one the file
    can't hold. `check` has to have passed.

    A block's new checksum is worked out from its old one and the change in its time, not from
    its bytes, so a block whose checksum was wrong in the recording has a wrong one in the copy.
    """
    size = _size(source)
    index_at, blocks, _, _ = layout(header, size)
    move = days * DAY
    if not blocks:
        copy.write(_tail(source, header, size, HEADER_LENGTH, _span(header, LATEST, 0))[0])
        return 0
    source.seek(index_at)
    index = _numbers(_read(source, INDEX_ENTRY * blocks, "its index"))
    times, places = index[0::3], index[1::3]
    if places[0] != HEADER_LENGTH:
        raise MefError(f"its first block is at byte {places[0]}, not right after the header")
    for n in range(1, blocks):
        if not places[n - 1] < places[n] < index_at:
            raise MefError(f"its index puts block {n} at byte {places[n]}, not after block {n - 1} "
                           "and before the index")
    _moved(min(times), move), _moved(max(times), move)     # before a byte of the rest is written

    # Every block but the last ends where the next one starts, so they are read many at a time.
    source.seek(HEADER_LENGTH)
    number = 0
    while number < blocks - 1:
        upto = number + 1
        while upto < blocks - 1 and places[upto] - places[number] < CHUNK:
            upto += 1
        chunk = bytearray(_read(source, places[upto] - places[number], f"block {number}"))
        for n in range(number, upto):
            _shift_block(chunk, places[n] - places[number], n, times[n], places[n + 1] - places[n] - BLOCK_HEADER, move)
        copy.write(chunk)
        number = upto

    last = bytearray(_read(source, BLOCK_START.size, f"block {number}"))
    compressed = BLOCK_START.unpack(last)[1]
    last += _read(source, BLOCK_HEADER - BLOCK_START.size + compressed, f"block {number}")
    _shift_block(last, 0, number, times[number], compressed, move)
    copy.write(last)

    blocks_end = places[number] + len(last)
    tail, (start, end) = _tail(source, header, size, blocks_end, _span(header, min(times), max(times)))
    for n in range(0, len(index), 3):
        index[n] += move
    copy.write(tail[:start])
    copy.write(_as_bytes(index))
    copy.write(tail[end:])
    return blocks


# --- the finished copy against the recording -----------------------------------------------------------

def verify(source: BinaryIO, copy: BinaryIO, header: bytes, days: int) -> dict:
    """Read the whole copy against the recording. Raises MefError saying everything that is wrong.

    The copy passes when
      - it has the recording's size, and its header is the shifted header;
      - every block is the recording's block but for its checksum and its time, and that time
        is the recording's plus the offset and is the one in the copy's index;
      - every index entry is the recording's but for its time, which moved by the offset;
      - everything else after the blocks is the recording's;
      - no time in its header, its blocks or its index is still within the recording's own days;
      - the checksum of the first block, the last, and CHECKSUMS_RECOMPUTED spread between them is
        the one the copy's bytes give (or was already wrong in the recording, which is counted).

    This reads both files itself and uses nothing shift_rest worked out. Returns what it counted:
    {"blocks", "checksums_recomputed", "checksums_wrong_in_recording"}.
    """
    move = days * DAY
    problems = []
    size = _size(source)
    if _size(copy) != size:
        raise MefError("the copy does not have the recording's size")
    copy.seek(0)
    new_header = _read(copy, HEADER_LENGTH, "the copy's header")
    if new_header != mef_header.shifted(header, days):
        problems.append("the copy's header is not the shifted header")
    index_at, blocks, _, _ = layout(header, size)
    counted = {"blocks": blocks, "checksums_recomputed": 0, "checksums_wrong_in_recording": 0}
    source.seek(HEADER_LENGTH), copy.seek(HEADER_LENGTH)
    if not blocks:
        if source.read() != copy.read():
            problems.append("it has no blocks, and the copy differs from it after the header")
    else:
        source.seek(index_at), copy.seek(index_at)
        old_index = _numbers(_read(source, INDEX_ENTRY * blocks, "its index"))
        new_index = _numbers(_read(copy, INDEX_ENTRY * blocks, "the copy's index"))
        old_times, new_times, places = old_index[0::3], new_index[0::3], old_index[1::3]
        if new_index[1::3] != places or new_index[2::3] != old_index[2::3]:
            problems.append("the copy's index changed in more than the times")
        unmoved = sum(1 for old, new in zip(old_times, new_times) if new != old + move)
        if unmoved:
            problems.append(f"{unmoved} index entries did not move by the offset")

        every = max(1, blocks // CHECKSUMS_RECOMPUTED)
        first, last = _span(header, min(old_times), max(old_times))        # the recording's own days
        start_b, end_b = mef_header.start_time(new_header), mef_header.end_time(new_header)
        left = sum(1 for time in (start_b, end_b, *new_times) if first <= time <= last)
        changed = wrong = length = 0
        source.seek(HEADER_LENGTH), copy.seek(HEADER_LENGTH)
        for n in range(blocks):
            if n < blocks - 1:
                length = places[n + 1] - places[n]
            else:
                length = BLOCK_HEADER + BLOCK_START.unpack(_read(source, BLOCK_START.size, f"block {n}"))[1]
                source.seek(places[n])
            a, b = _read(source, length, f"block {n}"), _read(copy, length, f"block {n} of the copy")
            checksum_a, _, time_a = BLOCK_START.unpack_from(a)
            checksum_b, _, time_b = BLOCK_START.unpack_from(b)
            view_a, view_b = memoryview(a), memoryview(b)
            # Bytes 0-3 are the checksum and 8-15 the time. Everything else has to be the recording's.
            if (view_b[4:8] != view_a[4:8] or view_b[16:] != view_a[16:]
                    or time_b != time_a + move or time_b != new_times[n]):
                changed += 1
            left += first <= time_b <= last
            if n % every == 0 or n == blocks - 1:
                counted["checksums_recomputed"] += 1
                if checksum_b != checksum(view_b[4:]):
                    if checksum_a != checksum(view_a[4:]):
                        counted["checksums_wrong_in_recording"] += 1
                    else:
                        wrong += 1
        if changed:
            problems.append(f"{changed} blocks of the copy did not move by the offset, or changed in more than the time")
        if wrong:
            problems.append(f"{wrong} of the {counted['checksums_recomputed']} block checksums recomputed are not the "
                            "ones the copy's bytes give")
        if left:
            problems.append(f"{left} times in the copy are still within the recording's own days")

        # What follows the blocks: the index, the discontinuity table, and any padding.
        blocks_end = places[blocks - 1] + length
        source.seek(blocks_end), copy.seek(blocks_end)
        tail_a, tail_b = source.read(), copy.read()
        start, end = index_at - blocks_end, index_at - blocks_end + INDEX_ENTRY * blocks
        if tail_a[:start] != tail_b[:start] or tail_a[end:] != tail_b[end:]:
            problems.append("the copy differs from the recording after the blocks, outside the index")
    if problems:
        raise MefError("the shifted copy is not right: " + "; ".join(problems))
    return counted
