import datetime
import struct

import pytest

from processor import mef_header
from processor.checksum import checksum
from processor.mef_header import MefError
from tests.conftest import DAY, START, TO_2000, make_header

END = START + 3 * DAY + 123_456


def test_checksum_is_the_mef_crc():
    # CRC-32 with polynomial 0xEB31D82E, start value 0xFFFFFFFF, no final XOR, of the usual check string.
    assert checksum(b"123456789") == 0xD2C22F51


def test_reads_times_and_frequency():
    header = make_header(hz=1024.0, end=END)
    mef_header.check(header)
    assert mef_header.start_time(header) == START
    assert mef_header.end_time(header) == END
    assert mef_header.sampling_frequency(header) == 1024.0
    assert mef_header.as_utc(START) == datetime.datetime(2015, 6, 17, 9, 30, 0)


def test_shift_moves_both_times_by_whole_days_and_fixes_the_checksum():
    header = make_header(end=END)
    days = mef_header.days_to(header, datetime.date(2000, 1, 1))
    assert days == TO_2000
    new = mef_header.shifted(header, days)
    mef_header.check(new)                                       # its checksum is right
    assert mef_header.as_utc(mef_header.start_time(new)) == datetime.datetime(2000, 1, 1, 9, 30, 0)
    assert mef_header.end_time(new) - mef_header.start_time(new) == END - START
    # Nothing else changed: only the two times and the checksum.
    assert new[:408] == header[:408] and new[424:1020] == header[424:1020]


def test_shift_leaves_an_unset_end_time():
    new = mef_header.shifted(make_header(end=0), -10)
    assert mef_header.end_time(new) == 0
    assert mef_header.start_time(new) == START - 10 * DAY


def test_shift_refuses_a_time_before_1970():
    with pytest.raises(MefError, match="before 1970"):
        mef_header.shifted(make_header(), -100_000)


@pytest.mark.parametrize("header, reason", [
    (make_header()[:500], "only 500 bytes"),
    (make_header(version=(3, 0)), "version 3.0"),
    (make_header(encrypted=1), "encrypted"),
    (make_header(start=0), "no start time"),
])
def test_check_refuses(header, reason):
    with pytest.raises(MefError, match=reason):
        mef_header.check(header)


def test_check_refuses_a_wrong_checksum():
    header = bytearray(make_header())
    struct.pack_into("<q", header, 408, START + 1)              # a changed byte, the old checksum
    with pytest.raises(MefError, match="checksum"):
        mef_header.check(bytes(header))


def test_version_2_0_is_read():
    mef_header.check(make_header(version=(2, 0)))


@pytest.mark.parametrize("hz, label", [(512.0, "512Hz"), (1024.0, "1024Hz"), (499.907, "499p907Hz"), (0.5, "0p5Hz")])
def test_frequency_label(hz, label):
    assert mef_header.frequency_label(hz) == label


@pytest.mark.parametrize("hz", [0.0, -5.0, float("nan"), float("inf")])
def test_sampling_frequency_refuses(hz):
    with pytest.raises(MefError, match="sampling frequency"):
        mef_header.sampling_frequency(make_header(hz=hz))


def test_shift_leaves_the_gmt_offset_and_the_time_of_day():
    """The time zone field (bytes 836-839, a 32-bit float) is not a date and is not touched."""
    header = bytearray(make_header())
    struct.pack_into("<f", header, 836, -5.0)
    struct.pack_into("<I", header, 1020, checksum(header[:1020]))
    new = mef_header.shifted(bytes(header), TO_2000)
    assert struct.unpack_from("<f", new, 836)[0] == -5.0
    assert (mef_header.start_time(new) - START) % DAY == 0
    assert (mef_header.end_time(new) - mef_header.end_time(bytes(header))) % DAY == 0
