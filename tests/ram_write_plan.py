"""Independent byte-for-byte oracle for the short One UI write workload."""

import array
import sys
import zlib

MIB = 1024 * 1024
PAGE = 4096


def little_endian(words):
    data = array.array("I", words)
    if data.itemsize != 4:
        raise ValueError("32-bit words required")
    if sys.byteorder == "big":
        data.byteswap()
    return data.tobytes()


def payload(seed, size):
    for _ in range(size // 4):
        seed ^= (seed << 13) % 2**32
        seed ^= seed >> 17
        seed ^= (seed << 5) % 2**32
        yield seed


def write_plan():
    # Only construct the first 16 MiB and selected random pages. Stream
    # untouched regions as runs of the fill byte when hashing the aperture.
    linear = bytearray(16 * MIB)
    scattered = {}
    rows = []
    for turn in (1, 2, 3):
        for size, count in ((MIB, 16), (128 * 1024, 128), (PAGE, 256)):
            data = little_endian(payload(0xa055c2d7 ^ (turn << 24) ^ size, size * count))
            if size == PAGE:
                page = 8191
                offsets = []
                for index in range(count):
                    page = (page * 1664525 + 1013904223) % 65536
                    offsets.append(page * PAGE)
                    chunk = data[index * size:(index + 1) * size]
                    if page * PAGE < len(linear):
                        linear[page * PAGE:(page + 1) * PAGE] = chunk
                    else:
                        scattered[page * PAGE] = chunk
                if len(set(offsets)) != count:
                    raise ValueError("Repeated offset")
            else:
                offsets = list(range(0, 16 * MIB, size))
                linear[:] = data
            rows.append([turn, size, count, zlib.crc32(little_endian(offsets)), zlib.crc32(data)])
    pos = len(linear)
    crc = zlib.crc32(linear)
    filler = b"\xCC" * MIB
    for offset, page in sorted(scattered.items()) + [(256 * MIB, b"")]:
        while pos < offset:
            step = min(offset - pos, MIB)
            crc = zlib.crc32(filler[:step], crc)
            pos += step
        crc = zlib.crc32(page, crc)
        pos += len(page)
    return rows, crc


if __name__ == "__main__":
    for item in write_plan():
        print(item)
