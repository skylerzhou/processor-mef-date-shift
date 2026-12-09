"""The MEF 2 header: what this processor reads from it and what it changes in it.

A MEF 2 file is one channel. Its first 1024 bytes are the header; every number
in it is little-endian. A time is uUTC: microseconds since 1970-01-01 00:00 UTC.

    161        1 when the technical part of the header (352 onwards) is encrypted
    163        byte order: 1 is little-endian
    164, 165   version, major and minor
    408-415    recording start time
    416-423    recording end time
    424-431    sampling frequency in Hz, a 64-bit float
    1020-1023  checksum of bytes 0-1019

The checksum is the MEF library's CRC-32 (see checksum.py).

The header is not the only place a recording's times are: every data block and
every entry of the block index holds one too. mef_file.py shifts those.
"""

import datetime
import math
import struct

from processor.checksum import checksum

HEADER_LENGTH = 1024
DAY = 86_400_000_000                       # microseconds
EPOCH = datetime.datetime(1970, 1, 1)
LATEST = 2 ** 63                           # a time has to stay below this: readers take it as a signed number

START_AT, END_AT, FREQUENCY_AT, CHECKSUM_AT = 408, 416, 424, 1020


class MefError(ValueError):
    """A file this processor can't shift. Its text says why."""


def check(header: bytes) -> None:
    """Raise MefError unless these are the 1024 bytes of a MEF 2 header whose times can be read and shifted."""
    if len(header) < HEADER_LENGTH:
        raise MefError(f"not a MEF 2 file: only {len(header)} bytes, the header alone is {HEADER_LENGTH}")
    if header[164] != 2:
        raise MefError(f"not a MEF 2 file: its header says version {header[164]}.{header[165]}")
    if header[161]:
        raise MefError("the technical part of its header is encrypted, so its times can't be read")
    if header[163] != 1:
        raise MefError(f"its header says byte order {header[163]}, and only little-endian (1) is read")
    if struct.unpack_from("<I", header, CHECKSUM_AT)[0] != checksum(header[:CHECKSUM_AT]):
        raise MefError("the checksum in its header is not the one its bytes give. Is the file whole?")
    if start_time(header) <= 0:
        raise MefError("its header has no start time")


def start_time(header: bytes) -> int:
    return struct.unpack_from("<q", header, START_AT)[0]


def end_time(header: bytes) -> int:
    """0 when the header has none."""
    return struct.unpack_from("<q", header, END_AT)[0]


def as_utc(time_uutc: int) -> datetime.datetime:
    try:
        return EPOCH + datetime.timedelta(microseconds=time_uutc)
    except OverflowError as e:
        raise MefError("a time in its header is past the year 9999") from e


def sampling_frequency(header: bytes) -> float:
    """The channel's sampling frequency in Hz."""
    hz = struct.unpack_from("<d", header, FREQUENCY_AT)[0]
    if not math.isfinite(hz) or hz <= 0:
        raise MefError(f"its header gives a sampling frequency of {hz} Hz")
    return hz


def frequency_label(hz: float) -> str:
    """512.0 -> "512Hz". A frequency that is not whole keeps up to 3 decimals, with "p" for the point: 499.907 -> "499p907Hz"."""
    if hz == int(hz):
        return f"{int(hz)}Hz"
    return f"{hz:.3f}".rstrip("0").replace(".", "p") + "Hz"


def days_to(header: bytes, date: datetime.date) -> int:
    """The whole number of days that moves the recording's start (in UTC) to that date."""
    return (date - as_utc(start_time(header)).date()).days


def shifted(header: bytes, days: int) -> bytes:
    """The header with its start and end time moved by that many days. The time of day stays.

    Three fields change: the start time, the end time, and the checksum. An end
    time that is not set (0) is left as it is. `check` has to have passed.
    """
    move = days * DAY
    new = bytearray(header[:HEADER_LENGTH])
    times = [(START_AT, start_time(header))]
    if end_time(header) > 0:
        times.append((END_AT, end_time(header)))
    for at, time in times:
        if not 0 < time + move < LATEST:
            raise MefError(f"{days} days would move a time in its header before 1970, or too late for the file to hold")
        struct.pack_into("<q", new, at, time + move)
    struct.pack_into("<I", new, CHECKSUM_AT, checksum(new[:CHECKSUM_AT]))
    return bytes(new)
