"""P16 diskless model. The secondary GPT is independent of the real device."""
import struct
import zlib

N = 122142720
ROOM = {"spare-256": (256, 0x4e000000), "spare-0": (0, 0), "spare-shift": (416, 0x50000000)}
PASS = ("ok", "compact", "tail-92", "partial", *ROOM)
EARLY = {
    "boot-area": "EXT CSD AREA", "cmdq": "EXT CSD MODE", "bad-array": "GPT ARRAY CRC",
    "wrong-userdata": "GPT ANCHOR", "sample-seq": "FACTORY SEQ CRC",
    "verify-last-4k": "DATA 4K", "dma-no-stop": "DMA STOP", "pll-source": "PLL SOURCE",
    **dict.fromkeys(("restore-addr", "restore-ctrl", "restore-cfg"), "DMA RESTORE"),
    "primary-92": "PRIMARY PROFILE", "header-third": "GPT UNSTABLE 3",
}
STOP = {
    "irq-again": (0, 0, "HANDOFF STATE"),
    "io-change": (0, 0, "HANDOFF PIO"),
    "bus-change": (0, 0, "HANDOFF PIO"),
    "size-again": (1, 0, "CARD CHANGED"),
    "timing-again": (1, 0, "CARD CHANGED"),
    "changed-primary": (2, 0, "PRIMARY CHANGED"),
    "changed-array": (3, 0, "ARRAY CHANGED"),
    "tail-signature": (4, 0, "TAIL SIGNATURE"),
    "tail-size": (4, 0, "TAIL HEADER"),
    "tail-extra": (4, 0, "TAIL HEADER"),
    "tail-crc": (4, 0, "TAIL CRC"),
    **dict.fromkeys(("tail-guid", "tail-alt", "tail-current", "tail-count", "tail-first",
                     "tail-last", "tail-stride", "tail-array-crc"), (4, 0, "TAIL GEOMETRY")),
    **dict.fromkeys(("tail-offset", "tail-high", "tail-past"), (4, 0, "TAIL RANGE")),
    "tail-mismatch": (5, 0, "TAIL ARRAY"),
    "changed-sample": (6, 0, "SAMPLE CHANGED"),
    "patch-change": (6, 0, "FINAL STATE"),
    "pio-crc": (6, 4, "PIO TRANSFER"),
    "pio-r1": (1, 6, "PIO TRANSFER"),
    "pio-fifo": (2, 7, "PIO TRANSFER"),
    "pio-auto": (3, 6, "PIO TRANSFER"),
    "tail-io": (4, 4, "PIO TRANSFER"),
    "pll-change-after": (6, 0, "PLL CHANGED"),
    "undo": (6, 0, "HOST RESTORE"),
}


def checksum(h):
    size, = struct.unpack_from("<I", h, 12)
    struct.pack_into("<I", h, 16, 0)
    struct.pack_into("<I", h, 16, zlib.crc32(h[:size]))


def medium(data, case):
    data = bytearray(data)
    h = data[512:1024]
    entries = data[1024:34 * 512]
    count = 50 if case == "compact" else 128
    struct.pack_into("<I", h, 12, 92 if case == "primary-92" else 512)
    struct.pack_into("<III", h, 80, count, 128, zlib.crc32(entries[:count * 128]))
    checksum(h)
    if case == "bad-array":
        data[1100] ^= 1
    data[512:1024] = h
    struct.pack_into("<QQ", h, 24, N - 1, 1)
    struct.pack_into("<Q", h, 72, N - 33)
    if case == "tail-92":
        struct.pack_into("<I", h, 12, 92)
    elif case == "tail-size":
        struct.pack_into("<I", h, 12, 96)
    elif case == "tail-offset":
        struct.pack_into("<Q", h, 72, N - 34)
    elif case == "tail-past":
        struct.pack_into("<Q", h, 72, N - 32)
    elif case == "tail-mismatch":
        entries[123] ^= 1
    for name, pos in {"signature": 0, "guid": 56, "alt": 32, "current": 24, "count": 80,
                      "first": 40, "last": 48, "stride": 84, "high": 76,
                      "array-crc": 88, "extra": 511}.items():
        if case == "tail-" + name:
            h[pos] ^= 1
    checksum(h)
    if case == "tail-crc":
        h[16] ^= 1
    return data + entries + h


def require(ok, detail):
    if not ok:
        raise ValueError(f"P16 mismatch: {detail}")


def check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected):
    magic, bad, ext, reads, window, words, cfg, blocks = counters
    starts, stops, ctrl, state, address, busy = dma
    first, writes, on, off, gates, polls = clock
    initial = 0x02200199
    saved = (0x3400, 0x2000, 0x51234560, 0)
    require(magic == 0xa0550001 and not bad and first == initial and not gates, (case, counters, clock))
    require(starts == stops, dma)
    if rejected:
        require(not lines and not any((writes, on, off, polls, ext, reads, window, words, starts,
                                       path_mask, pll_reads, *side)), "access after rejected DT")
        require((cfg, blocks) == (initial, 7) and tuple(dma[2:]) == saved, "initial state")
        return

    require(on == 1 and polls > 0 and writes > 0, "host never clocked")
    require(len(lines) == 4, lines)
    span = 13 if case == "compact" else 32
    # Phase one. CMD8, three headers, the primary array, two LP geometry
    # blocks, two reference pages and 17 + 33 MiB of verified reads.
    preflight = (1 + 3 + span + 2 + 2 * 8) * 512 + 50 * 2**20
    if case in EARLY:
        require(side == [0, 0, 0] and lines[1].startswith("STOP  " + EARLY[case]), (case, lines))
        if case in ("boot-area", "cmdq", "pll-source"):
            totals = 0, 0, 0, 512
        elif case == "header-third":
            totals = 3, 0, 0, 4 * 512
        elif case in ("bad-array", "wrong-userdata", "primary-92"):
            totals = 4, 0, 0, 36 * 512
        elif case == "sample-seq":
            totals = 391, 385, 0, 46 * 512 + 17 * 2**20
        elif case == "dma-no-stop":
            totals = 392, 386, 1, 54 * 512 + 17 * 2**20
        else:
            totals = 808, 802, 417, preflight
        require(ext == 1 and (reads, window, starts, words * 4) == totals, (case, totals, counters))
        if case.startswith("restore-") or case == "dma-no-stop":
            require(not off and cfg == initial ^ 10 and blocks == 8, "unsafe restoration")
            changed = (ctrl != saved[0], state != saved[1], address != saved[2], bool(busy))
            require(changed == tuple(case in (name, "dma-no-stop") for name in
                                     ("restore-ctrl", "restore-cfg", "restore-addr", "")), dma)
        else:
            require(off == 1 and (cfg, blocks) == (initial, 7) and tuple(dma[2:]) == saved, dma)
        return

    require(case in PASS or case in STOP, case)
    good = case in PASS
    step, fault, result = STOP.get(case, (6, 0, "DMA TO PIO 64K OK GPT BOTH OK READ ONLY"))
    require(window == 802 and starts == 417 and tuple(dma[2:]) == saved, "DMA not retired")
    halted = case in ("pio-r1", "pio-fifo", "tail-io")
    restored = not halted and case != "undo"
    require(off == int(not halted) and cfg == initial | (0 if restored else 2)
            and blocks == (1 if halted else 7), (case, clock, cfg, blocks))
    complete = good or case in ("undo", "pll-change-after")
    snapshots = 12 if complete or case == "patch-change" else 4 if case in ("irq-again", "bus-change") else 8
    require(side == [step, snapshots, int(case != "irq-again")], (case, side))
    require((path_mask, pll_reads) == ((511, 6) if complete else (63, 4)), "clock reads")
    expected = preflight + 512 * sum([1, 1, 32, 1, span, 128][:step - int(halted)])
    require((ext, reads, words * 4) == (1 + int(step > 0), 808 + max(step - 1, 0), expected),
            (case, counters, expected))
    size = 0 if step < 4 or case in ("tail-signature", "tail-size", "tail-extra", "tail-io") else (
        92 if case == "tail-92" else 512)
    irq = 0x100 if case == "irq-again" else 0
    event = {"pio-r1": 0x100, "pio-fifo": 0x100, "tail-io": 0x8100, "pio-crc": 0x9108,
             "pio-auto": 0x1108}.get(case, 0)
    room, base = ROOM.get(case, (448, 0x4e000000))
    expected_lines = [
        f"A05P16 {'OK' if good else 'STOP'} R{step} F{fault} BACK{int(restored)} EL{level} "
        f"N{50 if case == 'compact' else 128} Z{size}",
        f"S01020000 E{irq:08X} IA5000004 T{event:08X}",
        f"PA50000B0 A50000B4 A50000B8 B20 M3631 W{room} A{base:08X}",
        result,
    ]
    require(lines == expected_lines, (case, expected_lines, lines))
