"""Synthetic P17 primary and backup GPT pairs. No raw phone sectors."""
import struct
import zlib

import reopen_fixture as p16

N = p16.N
DENSE = ("ok", "t17-packed", "t17-pad", "t17-short", "tail-guid", "t17-missing", "t17-name", "t17-retry-header")
EARLY = p16.EARLY
PASS = ("ok", "compact", "tail-92", "t17-packed", "t17-padding", *p16.ROOM)
# Each row pins expected step, transport fault and the final text.
STOP = {
    **{k: row for k, row in p16.STOP.items() if row[0] < 4},
    "changed-sample": (4, 0, "SAMPLE CHANGED"), "pio-crc": (4, 4, "PIO TRANSFER"),
    "tail-io": (5, 4, "PIO TRANSFER"), "tail-signature": (5, 0, "TAIL SIGNATURE"),
    "tail-size": (5, 0, "TAIL HEADER"), "tail-extra": (5, 0, "TAIL HEADER"),
    "t17-reserved": (5, 0, "TAIL HEADER"), "t17-revision": (5, 0, "TAIL HEADER"),
    "tail-crc": (5, 0, "TAIL CRC"),
    **dict.fromkeys(("tail-alt", "tail-current", "tail-count", "tail-last", "tail-stride",
                    "tail-offset", "tail-high", "tail-past", "t17-last-low", "t17-first-low",
                    "t17-first-high", "t17-past", "t17-overflow", "t17-clamped", "t17-few"),
                   (5, 0, "TAIL UNSAFE")),
    "tail-mismatch": (6, 0, "TAIL ARRAY CRC"), "tail-array-crc": (6, 0, "TAIL ARRAY CRC"),
    "t17-array-io": (6, 4, "PIO TRANSFER"), "t17-repeat-io": (7, 4, "PIO TRANSFER"),
    "t17-last-io": (8, 4, "PIO TRANSFER"), "t17-retry-table": (7, 0, "TABLE CHANGED"),
    "t17-retry-header": (8, 0, "HEADER CHANGED"),
    **dict.fromkeys(("tail-guid", "tail-first", "t17-last", "t17-add", "t17-unused", "t17-mixed",
                     "t17-type", "t17-key", "t17-start", "t17-end", "t17-flags", "t17-name",
                     "t17-range", "t17-overlap", "t17-missing", "t17-name-unused"),
                    (8, 0, "DIFF")),
    **dict.fromkeys(("t17-short", "t17-pad"), (8, 0, "PAD")),
    "patch-change": (8, 0, "FINAL STATE"), "pll-change-after": (8, 0, "PLL CHANGED"),
    "undo": (8, 0, "HOST RESTORE"),
}
HALTED = ("pio-r1", "pio-fifo", "tail-io", "t17-array-io", "t17-repeat-io", "t17-last-io")


def primary(case):
    if case == "compact":
        return 50
    return 55 if case == "ok" or case.startswith("t17-") else 128


def secondary(case):
    if case in ("t17-pad", "t17-add", "t17-mixed", "t17-unused"):
        return 128
    return {"tail-count": 129, "t17-short": 50, "t17-few": 49, "t17-clamped": 2**32 - 1}.get(case, primary(case))


def medium(data, case):
    if primary(case) != 55:
        return p16.medium(data, case)
    disk = bytearray(data)
    p = disk[512:1024]
    slots = disk[1024:34*512]
    struct.pack_into("<I", p, 12, 512)
    struct.pack_into("<III", p, 80, 55, 128, zlib.crc32(slots[:55*128]))
    p16.checksum(p)
    disk[512:1024] = p
    b = p.copy()
    struct.pack_into("<I", b, 12, 92)
    struct.pack_into("<QQ", b, 24, N - 1, 1)
    start = {"t17-packed": N - 15, "t17-past": N - 14, "t17-overflow": 2**64 - 1}.get(case, N - 33)
    struct.pack_into("<Q", b, 72, start)
    if case == "t17-clamped":
        struct.pack_into("<I", b, 84, 2**32 - 1)
    if case in ("t17-last", "t17-mixed"):
        struct.pack_into("<Q", b, 48, N - 35)
    if case in ("t17-first-low", "t17-first-high"):
        struct.pack_into("<Q", b, 40, 33 if case == "t17-first-low" else 8193)
    if case == "t17-last-low":
        struct.pack_into("<Q", b, 48, 21979135)
    if case in ("t17-reserved", "t17-revision", "t17-mixed"):
        b[{"t17-reserved": 20, "t17-revision": 8, "t17-mixed": 56}[case]] ^= 1
    if case == "t17-add":
        struct.pack_into("<16s16sQQ", slots, 70*128, b"type", b"more", 8192, 8200)
    if case == "t17-unused":
        slots[-1] ^= 1
    if case == "t17-name-unused":
        slots[51*128 + 56] ^= 1
    if case == "t17-padding":
        slots[55*128] ^= 1  # outside the declared array, inside the last sector
    if case == "t17-missing":
        slots[34*128:35*128] = bytes(128)
    if case == "t17-overlap":
        struct.pack_into("<Q", slots, 43*128+32, 1102032)
    if case == "t17-range":
        struct.pack_into("<Q", slots, 49*128+40, N)
    for field, slot, pos in (("type", 35, 0), ("key", 44, 16), ("start", 50, 32), ("end", 50, 40),
                             ("flags", 44, 48), ("name", 35, 56)):
        if case == "t17-" + field or case == "t17-mixed":
            slots[(slot-1)*128+pos] ^= 1
    count = secondary(case)
    struct.pack_into("<I", b, 80, count)
    struct.pack_into("<I", b, 88, zlib.crc32(slots[:count*128]))
    p16.checksum(b)
    if case == "t17-packed":
        slots = bytes(18*512) + slots[:14*512]
    return disk + slots + b

# Header mask expected even for unsafe fields. The entry mask, first
# difference, number, first range, anchors and range defects are independent
# predictions, not computed by running the firmware decoder on its input.
HEAD = {
    "tail-current": 1, "tail-alt": 2, "tail-first": 4, "tail-last": 0x208, "tail-guid": 16,
    "tail-count": 0x120, "tail-stride": 64, "tail-array-crc": 128, "tail-offset": 1024,
    "tail-past": 1024, "tail-high": 1024, "t17-first-low": 0x204, "t17-first-high": 0x204,
    "t17-last-low": 0x208, "t17-few": 0x1a0, "t17-clamped": 0x1e0, "t17-overflow": 1024,
    "t17-past": 1024, "t17-last": 8, "t17-mixed": 0xb8,
    **dict.fromkeys(("t17-pad", "t17-short", "t17-add", "t17-unused"), 0xa0),
}
DIFF = {
    "t17-missing": (0x5f, 35, 1, 35, 1, 0), "t17-add": (0x9f, 71, 1, 71, 0, 0),
    "t17-unused": (0xc0, 128, 1, 0, 0, 0), "t17-mixed": (0x7e, 35, 3, 50, 7, 0),
    "t17-type": (2, 35, 1, 0, 1, 0), "t17-key": (4, 44, 1, 0, 2, 0),
    "t17-start": (8, 50, 1, 50, 4, 0), "t17-end": (16, 50, 1, 50, 4, 0),
    "t17-flags": (32, 44, 1, 0, 2, 0), "t17-name": (64, 35, 1, 0, 1, 0),
    "t17-range": (16, 50, 1, 50, 4, 1), "t17-overlap": (8, 44, 1, 44, 2, 2),
    "t17-name-unused": (64, 52, 1, 0, 0, 0),
}


def panel(case, dense=False):
    step, fault, reason = STOP.get(case, (8, 0, "READ ONLY"))
    a, b = primary(case), secondary(case)
    z = 92 if a == 55 or case == "tail-92" else 512
    restored = int(case not in HALTED and case != "undo")
    data = int(step >= 5)
    header = step >= 6 or reason == "TAIL UNSAFE"
    checked = int(step >= 7)
    stable = int(step == 8 and case not in ("t17-last-io", "t17-retry-header"))
    verdict = "OK" if case in PASS else reason if reason in ("DIFF", "PAD") else "STOP"
    h = HEAD.get(case, 128 if case in DIFF else 0)
    e, i, d, g, anchors, q = DIFF.get(case, (0, 0, 0, 0, 0, 0))
    stride = {"tail-stride": 129, "t17-clamped": 9999}.get(case, 128)
    start = {"tail-offset": N-34, "tail-past": N-32, "tail-high": 999999999,
             "t17-packed": N-15, "t17-past": N-14, "t17-overflow": 999999999}.get(case, N-33)
    first = {"tail-first": 35, "t17-first-low": 33, "t17-first-high": 8193}.get(case, 34)
    last = {"tail-last": N-33, "t17-last": N-35, "t17-mixed": N-35, "t17-last-low": 21979135}.get(case, N-34)
    live = 50 if dense else 3
    used = checked * (live + int(case == "t17-add") - int(case == "t17-missing"))
    return [
        f"A05P17 {verdict} R{step} F{fault} BACK{restored} DATA{data} H{h:03X} E{e:02X}",
        f"P Z512 N{a} S128 A2 F34 L{N-34} U{live}",
        f"B Z{z} N{min(999,b)} S{stride} A{start} F{first} L{last} U{used}" if header else "B UNVERIFIED",
        f"C{checked} X{stable} I{i} D{d} G{g} A{anchors} Q{q} {reason}",
    ]


def require(ok, detail):
    if not ok:
        raise ValueError(f"P17 mismatch: {detail}")


def check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected, *, dense=False):
    if rejected or case in EARLY:
        p16.check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected)
        return
    magic, bad, ext, reads, window, words, cfg, blocks = counters
    starts, stops, ctrl, state, address, busy = dma
    first, writes, on, off, gates, polls = clock
    require(case in PASS or case in STOP, case)
    stage, _, reason = STOP.get(case, (8, 0, "READ ONLY"))
    require(lines == panel(case, dense), (case, panel(case, dense), lines))
    require(magic == 0xa0550001 and not bad and first == 0x02200199 and not gates, counters)
    require(on == 1 and polls > 0 and writes > 0, clock)
    require(window == 802 and starts == stops == 417 and
            (ctrl, state, address, busy) == (0x3400, 0x2000, 0x51234560, 0), dma)
    halted = case in HALTED
    restored = not halted and case != "undo"
    span = (secondary(case) + 3) // 4
    last = span if halted and stage in (6, 7) else 1
    require(off == int(not halted) and cfg == first | (0 if restored else 2) and
            blocks == (last if halted else 7), (case, clock, cfg, blocks))
    complete = case in PASS or case in ("undo", "pll-change-after")
    finish = complete or reason in ("DIFF", "PAD", "FINAL STATE")
    snapshots = 12 if finish else 4 if case in ("irq-again", "bus-change") else 8
    require(side == [stage, snapshots, int(case != "irq-again")], (case, side))
    require((path_mask, pll_reads) == ((511, 6) if complete else (63, 4)), "clock reads")
    preflight = 1 + 3 + (primary(case) + 3) // 4 + 2 + 16
    extra = sum([1, 1, 32, 128, 1, span, span, 1][:stage-int(halted)])
    expected = 50*2**20 + 512*(preflight+extra)
    require((ext, reads, words*4) == (1 + int(stage > 0), 808 + max(stage-1, 0), expected),
            (case, counters, expected))
