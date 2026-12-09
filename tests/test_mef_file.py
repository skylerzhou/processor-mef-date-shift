import io
import struct

import pytest

from processor import mef_file, mef_header
from processor.checksum import change_for_time, checksum
from processor.mef_header import MefError
from tests.conftest import DAY, START, TO_2000, make_block, make_file, parts, with_header_checksum

MOVE = TO_2000 * DAY


def shifted(data: bytes, days: int = TO_2000) -> bytes:
    """The shifted copy of a test file, as the processor writes it."""
    header = data[:1024]
    mef_header.check(header)
    mef_file.check(io.BytesIO(data), header)
    copy = io.BytesIO()
    copy.write(mef_header.shifted(header, days))
    mef_file.shift_rest(io.BytesIO(data), copy, header, days)
    return copy.getvalue()


def verify(data: bytes, copy: bytes, days: int = TO_2000) -> dict:
    return mef_file.verify(io.BytesIO(data), io.BytesIO(copy), data[:1024], days)


def with_block_time(data: bytes, number: int, time: int, fix_checksum: bool = True) -> bytes:
    """The file with one block's time replaced (and, unless told not to, that block's checksum made right)."""
    p = parts(data)
    at = p["index"][number][1]
    block = bytearray(p["blocks"][number])
    struct.pack_into("<Q", block, 8, time)
    if fix_checksum:
        struct.pack_into("<I", block, 0, checksum(bytes(block[4:])))
    return data[:at] + bytes(block) + data[at + len(block):]


# --- the shift ---------------------------------------------------------------------------------------

def test_every_time_moves_by_the_offset():
    data = make_file()
    before, after = parts(data), parts(shifted(data))
    assert after["start"] == before["start"] + MOVE and after["end"] == before["end"] + MOVE
    assert after["block_times"] == [t + MOVE for t in before["block_times"]]
    assert after["index_times"] == [t + MOVE for t in before["index_times"]]
    assert after["block_times"] == after["index_times"]


def test_nothing_else_changes():
    data = make_file()
    copy = shifted(data)
    before, after = parts(data), parts(copy)
    assert len(copy) == len(data)
    assert after["samples"] == before["samples"]
    assert after["table"] == before["table"]
    assert [entry[1:] for entry in after["index"]] == [entry[1:] for entry in before["index"]]
    # Every differing byte is in the header's two times or checksum, a block's checksum or time, or an index time.
    allowed = set(range(408, 424)) | set(range(1020, 1024))
    for _, at, _ in before["index"]:
        allowed |= set(range(at, at + 4)) | set(range(at + 8, at + 16))
    for n in range(len(before["index"])):
        allowed |= set(range(before["index_at"] + 24 * n, before["index_at"] + 24 * n + 8))
    assert {i for i, (a, b) in enumerate(zip(data, copy)) if a != b} <= allowed


def test_every_checksum_in_the_copy_is_right():
    copy = shifted(make_file())
    mef_header.check(copy[:1024])
    assert all(parts(copy)["block_checksums_right"])


def test_the_checksum_worked_out_from_the_time_is_the_one_the_bytes_give():
    block = make_block(START, 4)
    new_time = START + MOVE
    change = change_for_time(START, new_time, len(block) - 16)
    moved = block[:8] + struct.pack("<Q", new_time) + block[16:]
    assert struct.unpack_from("<I", block)[0] ^ change == checksum(moved[4:])


def test_no_time_of_the_recording_is_left_anywhere_in_the_copy():
    data = make_file()
    copy = shifted(data)
    first, last = START - DAY, parts(data)["end"] + DAY
    assert not [at for at in range(len(copy) - 7) if first <= int.from_bytes(copy[at:at + 8], "little") <= last]


def test_a_shift_forward_and_one_block_and_no_blocks():
    assert parts(shifted(make_file(), 30))["block_times"][0] == START + 30 * DAY
    one = make_file(blocks=1)
    assert parts(shifted(one))["block_times"] == [START + MOVE]
    assert verify(one, shifted(one))["blocks"] == 1
    none = make_file(blocks=0)
    copy = shifted(none)
    assert len(copy) == 1024 and mef_header.start_time(copy) == START + MOVE
    assert verify(none, copy)["blocks"] == 0


def test_padding_after_the_tables_is_kept():
    data = make_file(padding=b"\0" * 64)
    assert shifted(data)[-64:] == b"\0" * 64
    verify(data, shifted(data))


# --- files that are refused before anything is written ---------------------------------------------------

def refused(data: bytes) -> str:
    with pytest.raises(MefError) as error:
        shifted(data)
    return str(error.value)


def test_a_file_cut_short_is_refused():
    assert "Is the file whole?" in refused(make_file()[:-40])


def test_a_first_or_last_block_with_a_wrong_checksum_is_refused():
    data = make_file()
    for number in (0, 5):
        broken = with_block_time(data, number, parts(data)["block_times"][number], fix_checksum=False)
        at = parts(data)["index"][number][1]
        broken = broken[:at] + b"\x01\x02\x03\x04" + broken[at + 4:]
        assert f"checksum of block {number}" in refused(broken)


def test_a_block_whose_time_is_not_its_index_entrys_is_refused():
    data = make_file()
    assert "block 0 and its index entry" in refused(with_block_time(data, 0, START + 5))
    assert "block 2 and its index entry" in refused(with_block_time(data, 2, START + 5))     # found by shift_rest


def test_a_time_of_the_recording_outside_the_known_places_is_refused():
    in_padding = make_file(padding=struct.pack("<Q", START + 7))
    assert "outside its header, its blocks and its index" in refused(in_padding)
    data = bytearray(make_file())
    struct.pack_into("<q", data, 600, START + 7)                # as if written into a comment field
    assert "byte 600 of its header" in refused(with_header_checksum(bytes(data)))


def test_any_date_in_the_padding_is_refused_even_outside_the_recording():
    written_on = 1_600_000_000_000_000                          # 2020, years after the recording
    assert "read as a time" in refused(make_file(padding=struct.pack("<Q", written_on)))


def test_other_block_header_lengths_are_refused():
    data = bytearray(make_file())
    struct.pack_into("<H", data, 832, 300)
    assert "block headers of 300 bytes" in refused(with_header_checksum(bytes(data)))


def test_a_shift_before_1970_is_refused():
    with pytest.raises(MefError, match="before 1970"):
        shifted(make_file(), -100_000)


# --- the check of the finished copy --------------------------------------------------------------------

def test_a_right_copy_passes():
    data = make_file()
    counted = verify(data, shifted(data))
    assert counted == {"blocks": 6, "checksums_recomputed": 6, "checksums_wrong_in_recording": 0}


def not_right(data: bytes, copy: bytes) -> str:
    with pytest.raises(MefError) as error:
        verify(data, copy)
    return str(error.value)


def test_a_copy_with_only_its_header_shifted_does_not_pass():
    data = make_file()
    said = not_right(data, mef_header.shifted(data[:1024], TO_2000) + data[1024:])
    assert "6 index entries did not move" in said and "6 blocks of the copy did not move" in said
    assert "still within the recording's own days" in said


def test_one_block_left_with_its_real_time_does_not_pass():
    data = make_file()
    copy = with_block_time(shifted(data), 3, parts(data)["block_times"][3])
    said = not_right(data, copy)
    assert "1 blocks of the copy did not move" in said and "1 times in the copy are still within" in said


def test_one_index_entry_left_with_its_real_time_does_not_pass():
    data = make_file()
    copy = bytearray(shifted(data))
    struct.pack_into("<Q", copy, parts(data)["index_at"] + 24 * 4, parts(data)["index_times"][4])
    assert "1 index entries did not move" in not_right(data, bytes(copy))


def test_a_changed_sample_does_not_pass():
    data = make_file()
    copy = bytearray(shifted(data))
    copy[parts(data)["index"][2][1] + 300] ^= 0xFF
    assert "changed in more than the time" in not_right(data, bytes(copy))


def test_a_wrong_checksum_in_the_copy_does_not_pass():
    data = make_file()
    copy = bytearray(shifted(data))
    copy[parts(data)["index"][1][1]] ^= 0xFF
    assert "block checksums recomputed are not the ones" in not_right(data, bytes(copy))


def test_a_changed_discontinuity_table_or_size_does_not_pass():
    data = make_file()
    copy = bytearray(shifted(data))
    copy[-1] ^= 0xFF
    assert "after the blocks, outside the index" in not_right(data, bytes(copy))
    assert "size" in not_right(data, shifted(data) + b"\0")


def test_a_middle_block_whose_checksum_was_already_wrong_keeps_a_wrong_one_and_is_counted():
    """Pinned on purpose: the new checksum is worked out from the old one, so a wrong one stays wrong."""
    data = bytearray(make_file())
    data[parts(bytes(data))["index"][2][1]] ^= 0xFF
    data = bytes(data)
    copy = shifted(data)
    assert parts(copy)["block_checksums_right"] == [True, True, False, True, True, True]
    assert parts(copy)["block_times"][2] == parts(data)["block_times"][2] + MOVE
    assert verify(data, copy)["checksums_wrong_in_recording"] == 1
