"""P18 synthetic media, expected panels and independent exact transfer counts."""
import struct
import zlib

import reopen_fixture as p16
import tail_fixture as p17

N = p16.N
TABLE = 32 * 512
STAGES = [1, 1, 32, 128, 1, 32, 32] + [1]*32 + [1, 1, 32, 128]
INJECT = (6, 7, 8, 23, 39, 40, 41, 42, 43)
EARLY = p16.EARLY
PASS = ("ok", "partial", *p16.ROOM)
DENSE = ("ok", "s18-pad", "s18-stale", "s18-blank", "s18-ff", "s18-mixed", "s18-shift",
         "s18-55", "s18-wrong-range", "s18-flip6", "s18-flip23", "s18-flip39", "s18-io39")
STOP = {
    **{k: row for k, row in p17.STOP.items() if row[0] < 6 and not k.startswith("t17-")},
    **dict.fromkeys(("compact", "tail-first", "s18-b512", "s18-b55"), (5, 0, "SCAN PROFILE")),
    **dict.fromkeys(("tail-guid", "s18-pad", "s18-wrong-range", "s18-zero-crc"), (43, 0, "GPT DIFF")),
    **dict.fromkeys(("tail-mismatch", "tail-array-crc", "s18-stale", "s18-blank", "s18-ff",
                     "s18-mixed", "s18-shift", "s18-50", "s18-55", "s18-14", "s18-padff",
                     "s18-ff-crc"), (43, 0, "STABLE CRC")),
    **{f"s18-io{x}": (x, 4, "PIO TRANSFER") for x in INJECT},
    **{f"s18-flip{x}": (43, 0, "READ VARIES") for x in INJECT if x < 40},
    "s18-late-single": (23, 4, "PIO TRANSFER"),
    "s18-flip40": (40, 0, "HEADER CHANGED"), "s18-flip41": (41, 0, "PRIMARY CHANGED"),
    "s18-flip42": (42, 0, "ARRAY CHANGED"), "s18-flip43": (43, 0, "SAMPLE CHANGED"),
    "patch-change": (43, 0, "FINAL STATE"), "pll-change-after": (43, 0, "PLL CHANGED"),
    "undo": (43, 0, "HOST RESTORE"),
}
HALTED = ("pio-r1", "pio-fifo", "tail-io", *(f"s18-io{x}" for x in INJECT))


def medium(data, case):
    if not case.startswith("s18-"):
        disk = p16.medium(data, case)
        if case not in ("tail-size", "tail-extra", "tail-crc", "tail-signature"):
            h = disk[-512:]
            struct.pack_into("<I", h, 12, 92)
            p16.checksum(h)
            disk[-512:] = h
        return disk
    disk = p17.medium(data, "ok" if case == "s18-b55" else "t17-pad")
    h = disk[-512:]
    h[56] ^= 1
    slots = disk[-TABLE-512:-512]
    if case == "s18-b512":
        struct.pack_into("<I", h, 12, 512)
    elif case in ("s18-blank", "s18-zero-crc"):
        slots[:] = bytes(TABLE)
    elif case == "s18-ff":
        slots[:] = b"\xff" * TABLE
    elif case == "s18-mixed":
        slots[5*512:10*512] = b"\xff" * (5*512)
        slots[43*128+32] ^= 1
    elif case == "s18-shift":
        slots[:] = bytes(18*512) + slots[:14*512]
    elif case == "s18-stale":
        slots[34*128+56] ^= 1
    elif case == "s18-wrong-range":
        struct.pack_into("<Q", slots, 49*128+32, N)
    # Keep the former stored CRC unless the case calls for another convention.
    candidates = {
        "s18-50": slots[:50*128], "s18-55": slots[:55*128], "s18-14": slots[:14*512],
        "s18-padff": slots[:55*128] + b"\xff" * (TABLE-55*128),
        "s18-ff-crc": b"\xff" * TABLE, "s18-zero-crc": slots, "s18-wrong-range": slots,
    }
    if case in candidates:
        struct.pack_into("<I", h, 88, zlib.crc32(candidates[case]))
    p16.checksum(h)
    disk[-TABLE-512:] = slots + h
    return disk


def model(case, dense):
    # The summary auditor needs only synthetic slot positions and equality.
    # During execution the oracle receives the exact bytes used by QEMU.
    import check_phone_storage as lab
    a = lab.gpt.variant(lab.make_table(case), case)
    if dense:
        for i in range(50):
            off = 1024+i*128
            if not any(a[off:off+16]):
                struct.pack_into("<16s16sQQ", a, off, b"example", bytes([i]), 100+2*i, 101+2*i)
    return medium(a, case)


def stats(case, disk):
    p = disk[1024:34*512]
    count, = struct.unpack_from("<I", disk, 512+80)
    stored, = struct.unpack_from("<I", disk, len(disk)-512+88)
    samples = [bytearray(disk[-TABLE-512:-512]) for _ in range(3)]
    if case.startswith("s18-flip"):
        step = int(case[8:])
        if step < 40:
            samples[min(step-6, 2)][-4 if step <= 7 else (40-step)*512-4] ^= 1
    first = samples[0]
    checked = sum(1 << i for i, data in enumerate(samples) if zlib.crc32(data) == stored)

    def sectors(data):
        return [data[i:i+512] for i in range(0, TABLE, 512)]
    base = sectors(first)
    m, s = ([i for i, (a, b) in enumerate(zip(base, sectors(other)), 1) if a != b] for other in samples[1:])
    zero, erased = base.count(bytes(512)), base.count(b"\xff"*512)
    chunks = [i//128+1 for i in range(0, TABLE, 128) if any(first[i:i+128])]
    used = [i for i in range(0, count*128, 128) if any(p[i:i+16])]
    exact = sum(p[i:i+128] == first[i:i+128] for i in used)
    ranges = [i//128+1 for i in used if p[i+32:i+48] == first[i+32:i+48]]
    anchors = sum(1 << bit for bit, i in enumerate((35, 44, 50)) if i in ranges)
    offset = next((i+1 for i in range(32) if first.startswith(p[:count*128], i*512)), 0)
    choices = (first[:50*128], first[:55*128], first[:14*512], p[:55*128].ljust(TABLE, b"\0"),
               p[:55*128].ljust(TABLE, b"\xff"), p, bytes(TABLE), b"\xff"*TABLE)
    flags = sum(1 << bit for bit, x in enumerate(choices) if zlib.crc32(x) == stored)
    return (checked, len(m), len(s), min(m, default=0), min(s, default=0),
            zero, erased, len(chunks), min(chunks, default=0), max(chunks, default=0),
            len(used), exact, len(ranges), anchors, offset, flags)


def panel(case, dense=False, disk=None):
    step, fault, reason = STOP.get(case, (43, 0, "READ ONLY"))
    if disk is None:
        disk = model(case, dense)
    h = p17.HEAD.get(case, 0)
    if case.startswith("s18-"):
        h = 0x10
        for pos, bit in ((80, 5), (88, 7)):
            if disk[512+pos:516+pos] != disk[-512+pos:-508+pos]:
                h |= 1 << bit
    verdict = "OK" if case in PASS else "STOP"
    back = int(case not in HALTED and case != "undo")
    ok = int(step == 43 and reason not in ("PIO TRANSFER", "SAMPLE CHANGED"))
    k = int(step >= 40)
    c, m, s, i, j, z, v, n, b, t, u, e, r, a, o, y = stats(case, disk) if k else [0]*16
    return [
        f"A05P18 {verdict} R{step} F{fault} BACK{back} DATA{int(step >= 5)} H{h:03X}",
        f"C{c} M{m} S{s} X{int(step > 40)} P{int(step > 42)} D{ok} K{k} I{i} J{j}",
        f"Z{z} V{v} N{n} B{b} T{t} U{u} E{e} R{r} A{a} O{o} Y{y:02X}",
        reason,
    ]


def require(ok, detail):
    if not ok:
        raise ValueError(f"P18 mismatch: {detail}")


def check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected,
          *, dense=False, disk=None, scsi=False):
    if rejected or case in EARLY:
        p16.check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected)
        return
    magic, bad, ext, reads, window, words, cfg, blocks = counters
    starts, stops, ctrl, state, address, busy = dma
    first, writes, on, off, gates, polls = clock
    require(case in PASS or case in STOP, case)
    stage, _, reason = STOP.get(case, (43, 0, "READ ONLY"))
    want = panel(case, dense, disk)
    if scsi:
        # Independently count the early READ(10) and the closing READ(16).
        verified = int(stage >= 5) + int(stage == 43 and reason not in ("PIO TRANSFER", "SAMPLE CHANGED"))
        want[0] = want[0].replace("A05P18", "A05QS1") + f" CDB{verified}"
    require(lines == want, (case, want, lines))
    require(magic == 0xa0550001 and not bad and first == 0x02200199 and not gates, counters)
    require(on == 1 and polls > 0 and writes > 0, clock)
    require(window == 802 and starts == stops == 417 and
            (ctrl, state, address, busy) == (0x3400, 0x2000, 0x51234560, 0), dma)
    halted = case in HALTED
    restored = not halted and case != "undo"
    require(off == int(not halted) and cfg == first | (0 if restored else 2) and
            blocks == (STAGES[stage-1] if halted else 7), (case, clock, cfg, blocks))
    complete = case in PASS or case in ("undo", "pll-change-after")
    finish = complete or reason in ("STABLE CRC", "READ VARIES", "GPT DIFF", "FINAL STATE")
    snapshots = 12 if finish else 4 if case in ("irq-again", "bus-change") else 8
    require(side == [stage, snapshots, int(case != "irq-again")], (case, side))
    require((path_mask, pll_reads) == ((511, 6) if complete else (63, 4)), "clock reads")
    count = 55 if case.startswith("s18-") else 50 if case == "compact" else 128
    preflight = 1 + 3 + (count + 3) // 4 + 2 + 16
    extra = sum(STAGES[:stage-int(halted)])
    expected = 50*2**20 + 512*(preflight+extra)
    require((ext, reads, words*4) == (1 + int(stage > 0), 808 + max(stage-1, 0), expected),
            (case, counters, expected))
