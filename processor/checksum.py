"""The MEF 2 checksum, and how it changes when a block's time changes.

The checksum is the CRC-32 of the MEF library: polynomial 0xEB31D82E, start
value 0xFFFFFFFF, nothing done to the result, stored little-endian.
"""

import functools

_POLYNOMIAL = 0xEB31D82E


def _checksum_table() -> tuple:
    table = []
    for byte in range(256):
        value = byte
        for _ in range(8):
            value = (value >> 1) ^ _POLYNOMIAL if value & 1 else value >> 1
        table.append(value)
    return tuple(table)


_TABLE = _checksum_table()


def checksum(data: bytes) -> int:
    """The MEF checksum of these bytes."""
    value = 0xFFFFFFFF
    for byte in data:
        value = (value >> 8) ^ _TABLE[(value ^ byte) & 0xFF]
    return value


# --- the checksum of a block whose time changed, without reading its samples ---------------------------
#
# A CRC is linear: when two messages of the same length differ in a few bytes, their checksums differ by
# the checksum (start value 0) of the difference, which is zeros everywhere else. Zeros before the
# difference give 0, and each zero byte after it multiplies by x^8 modulo the polynomial. So a block's new
# checksum is its old one, XOR the checksum of (old time XOR new time), multiplied by x^(8 * the number
# of bytes after the time). That takes a few steps per block, however long the block is. It is only right
# when the old checksum was.

def _multiply(a: int, b: int) -> int:
    """a times b modulo the polynomial. Both are in the checksum's bit order: bit 31 is x^0."""
    if not a:
        return 0
    bit, product = 1 << 31, 0
    while True:
        if a & bit:
            product ^= b
            if not a & (bit - 1):
                return product
        bit >>= 1
        b = (b >> 1) ^ _POLYNOMIAL if b & 1 else b >> 1


@functools.lru_cache(maxsize=65536)
def _x_to_the(power: int) -> int:
    """x^power modulo the polynomial."""
    result, square = 1 << 31, 1 << 30          # x^0, x^1
    while power:
        if power & 1:
            result = _multiply(result, square)
        square = _multiply(square, square)
        power >>= 1
    return result


def change_for_time(old_time: int, new_time: int, bytes_after: int) -> int:
    """What to XOR into a block's checksum when its 8-byte time changes. `bytes_after` is how many checksummed bytes follow the time."""
    difference, value = old_time ^ new_time, 0
    for _ in range(8):
        value = (value >> 8) ^ _TABLE[(value ^ difference) & 0xFF]
        difference >>= 8
    return _multiply(_x_to_the(8 * bytes_after), value)
