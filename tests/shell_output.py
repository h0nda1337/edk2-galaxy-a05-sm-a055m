"""Independent checks on the UEFI Shell output from PL011 and the GOP."""

import re
import struct
import zlib

from expanded_memory import combine
from memory_report import PAGE
from shell_fixture import HEIGHT, WIDTH

ANSI = re.compile(rb"\x1b\[[0-9;?=]*[a-zA-Z]")
REGION = re.compile(rb"^(\w+)\s+([0-9A-F]{16})-([0-9A-F]{16}) +([0-9A-F]{16}) +[0-9A-F]{16}\r?$", re.M)
SUMMARY = re.compile(rb"^\s*(Available|Reserved)\s*:\s*([\d,]+) Pages \(([\d,]+) Bytes\)", re.M)
TOTAL = re.compile(rb"^Total Memory:\s*[\d,]+ MB \(([\d,]+) Bytes\)", re.M)


def number(text):
    return int(text.replace(b",", b""))


def check_shell_map(text, expected):
    """Verify individual descriptors as well as the decimal summary."""
    records = []
    counts = {b"Available": 0, b"Reserved": 0}
    for kind, start, end, pages in REGION.findall(text):
        lo, hi, size = int(start, 16), int(end, 16) + 1, int(pages, 16) * PAGE
        if kind not in (b"Reserved", b"Available", b"LoaderCode", b"LoaderData",
                        b"BS_Data", b"BS_Code", b"RT_Data", b"RT_Code"):
            raise ValueError(f"Unexpected Shell descriptor {kind!r}")
        if hi - lo != size or lo % PAGE or not size:
            raise ValueError("Inconsistent Shell descriptor extent")
        records.append((lo, hi, kind == b"Reserved"))
        if kind in counts:
            counts[kind] += size
    if combine(records) != expected:
        raise ValueError("Shell memmap does not cover exactly the expected banks and reservations")
    summary = SUMMARY.findall(text)
    if sorted(row[0] for row in summary) != sorted(counts):
        raise ValueError("Incomplete or duplicated memmap summary")
    for name, pages, size in summary:
        if number(size) != counts[name] or number(pages) * PAGE != counts[name]:
            raise ValueError(f"Invalid summary count for {name!r}")
    total = sum(hi - lo for lo, hi, reserved in expected if not reserved)
    if list(map(number, TOTAL.findall(text))) != [total] or not 0 < counts[b"Available"] < total:
        raise ValueError("Invalid total or available memory in memmap")
    return counts[b"Available"], total, counts[b"Reserved"]


def scanout(data, stride):
    """Extract the visible x8r8g8b8 rows, excluding the per-line padding."""
    if len(data) != stride * HEIGHT or stride < WIDTH * 4 or stride % 4:
        raise ValueError("Invalid scanout dimensions")
    rows = [data[y:y + WIDTH * 4] for y in range(0, len(data), stride)]
    pixels = b"".join(rows)
    # The stock HII font is 8 by 19 pixels. A final text screen needs multiple
    # populated rows and dark margins, unlike the earlier white SEC stripes.
    if (pixels.count(b"\x98\x98\x98\x00") < 500 or
            any(pixels[:WIDTH * 4 * 80]) or any(pixels[-WIDTH * 4 * 80:]) or
            sum(bool(row.strip(b"\0")) for row in rows) < 60):
        raise ValueError("GOP contains no readable multi-line console")
    return rows


def save_png(path, rows):
    """Encode a raw QMP scanout as an RGB PNG without a windowing system."""
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    if len(rows) != HEIGHT or any(len(row) != WIDTH * 4 for row in rows):
        raise ValueError("Incomplete GOP capture")
    raster = bytearray()
    for row in rows:
        rgb = bytearray(WIDTH * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        raster.append(0)
        raster.extend(rgb)
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
                     chunk(b"IDAT", zlib.compress(raster, 9)) + chunk(b"IEND", b""))
