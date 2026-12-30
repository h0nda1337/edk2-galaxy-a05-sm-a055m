"""Synthetic GPT variants for A05P9. No sector is copied from a device."""

import struct
import zlib

HEADER = struct.Struct("<8s4I4Q16sQ3I")
GATED = ("gated-observed", "gated-observed-alt")
VARIANT = {"header96": 1, "header512": 1, "wide": 4, "shifted": 2}
PASS = ("gated-observed", "compact", *VARIANT)
# Byte offsets in a 512-byte GPT header, field size and an independent
# expectation for the rejection mask. The remaining fields stay valid.
BAD_FIELDS = {
    "revision": (8, "I", 0x10001, 1),
    "short-header": (12, "I", 91, 2),
    "long-header": (12, "I", 513, 2),
    "size-wrap": (12, "I", 0xffffffff, 2),
    "reserved-field": (20, "I", 1, 4),
    "self": (24, "Q", 2, 8),
    "gated-observed-alt": (32, "Q", 122142718, 16),
    "first-small": (40, "Q", 33, 32),
    "first-large": (40, "Q", 8193, 32),
    "last-small": (48, "Q", 21979135, 64),
    "last-large": (48, "Q", 122142720 - 33, 64),
    "array-header": (72, "Q", 1, 128),
    "array-pit": (72, "Q", 34, 128),
    "few": (80, "I", 49, 256),
    "many": (80, "I", 129, 256),
    "count-wrap": (80, "I", 0xffffffff, 256),
    "stride": (84, "I", 192, 512),
    "stride-wrap": (84, "I", 0xffffffff, 512),
    "span": (84, "I", 256, 1024),
    "array-overrun": (72, "Q", 3, 1024),
    "high-lba": (72, "Q", (1 << 32) + 2, 8192 | 128),
}
FLAGS = {k: v[3] for k, v in BAD_FIELDS.items()}
FLAGS.update({"bad-crc": 2048, "ext-crc": 2048 | 4096, "ext-data": 4096,
              "multi": 1 | 4 | 16 | 32 | 64 | 256 | 512})
INDEX = {"wrong-boot": 35, "wrong-super": 44, "wrong-userdata": 50, "blank-slot": 44,
         "wide-tail": 1, "overlap": 45, "boot-overlap": 36, "under": 2, "over": 50, "reversed": 2}
STOP = {
    **dict.fromkeys(FLAGS, "GPT HEADER"),
    **dict.fromkeys(("wrong-boot", "wrong-super", "wrong-userdata", "blank-slot"), "GPT ANCHOR"),
    **dict.fromkeys(("under", "over", "reversed"), "GPT RANGE"),
    "bad-gpt": "GPT SIGNATURE", "bad-array": "GPT ARRAY CRC", "wide-tail": "GPT EXTENSION",
    "overlap": "GPT OVERLAP", "boot-overlap": "GPT OVERLAP",
    "round2": "DMA MISMATCH", "round3": "DMA MISMATCH",
}
PANEL = set(FLAGS) | set(INDEX) | {"bad-array"}


def variant(table, case):
    if case not in (*PASS, *STOP) or case in ("bad-gpt", "bad-crc", "bad-array"):
        return table
    header = memoryview(table)[512:1024]
    old = table[1024:34 * 512]
    wide = case in ("wide", "wide-tail")
    stride = 256 if wide else 128
    count = 64 if wide else 50 if case == "compact" else 100 if case == "shifted" else 128
    array = 3 if case == "shifted" else 2
    entries = bytearray(count * stride)
    for i in range(count):
        entries[i * stride:i * stride + 128] = old[i * 128:i * 128 + 128]

    if case == "wide-tail":
        entries[255] = 1
    if case == "blank-slot":
        entries[43 * stride:43 * stride + 16] = bytes(16)
    if case == "wrong-boot":
        entries[34 * stride + 56] = ord("B")
    if case == "over":
        struct.pack_into("<Q", entries, 49 * stride + 40, 122142720 - 33)
    if case in ("under", "reversed", "boot-overlap"):
        slot, start, end = {"under": (1, 33, 4096), "reversed": (1, 9000, 8192),
                            "boot-overlap": (35, 1102031, 1102032)}[case]
        struct.pack_into("<16s16sQQ", entries, slot * stride, b"type", b"other", start, end)

    table[1024:34 * 512] = bytes(len(old))
    table[array * 512:array * 512 + len(entries)] = entries
    size = 512 if case == "header512" else 96 if case in ("header96", "ext-crc", "ext-data") else 92
    struct.pack_into("<II", header, 12, size, 0)
    struct.pack_into("<QIII", header, 72, array, count, stride, zlib.crc32(entries))
    if case == "ext-data":
        header[95] = 1
    if case in BAD_FIELDS:
        offset, fmt, value, _ = BAD_FIELDS[case]
        struct.pack_into("<" + fmt, header, offset, value)
    if case == "multi":
        for key in ("revision", "reserved-field", "gated-observed-alt", "first-small",
                    "last-large", "many", "stride"):
            offset, fmt, value, _ = BAD_FIELDS[key]
            struct.pack_into("<" + fmt, header, offset, value)
    struct.pack_into("<I", header, 16, zlib.crc32(header[:size]))
    if case == "ext-crc":
        header[95] = 1
    return table


def check_panel(case, table, lines, counters, clock, observed=False):
    _, rev, size, _, _, my, alt, first, last, _, array, count, stride, _ = HEADER.unpack_from(table, 512)
    expected = [f"STOP  {STOP[case]} F{FLAGS.get(case, 0):04X} I{INDEX.get(case, 0)} SET {int(observed or case in GATED)} BACK 1",
                f"REV {rev:08X} SIZE {size:08X} MY {my:08X} ALT {alt:08X}",
                f"U {first:08X} {last:08X} A {array & 0xffffffff:08X} N {count:08X} E {stride:08X}"]
    if lines[1:] != expected:
        raise ValueError(f"{case}: invalid GPT report {lines}, expected {expected}")
    n = 1 if case in FLAGS else 2
    if counters[2:6] != [1, n, 0, (2 if n == 1 else 34) * 128]:
        raise ValueError(f"{case}: unexpected access after invalid GPT {counters}")
    if counters[6:] != [clock[0], 7] or clock[4]:
        raise ValueError(f"{case}: unclean stop {clock} {counters}")
