"""Independent oracle for QX1. Two DMA sweeps followed by P18's three PIO samples."""

import struct
import zlib

import reopen_fixture as p16
import rescan_fixture as p18

from rescan_fixture import medium as medium

TAGS = ("missing-cross-tag", "valued-cross-tag")
READ_FAULTS = {
    "x1-crc1": (1, "DMA ERROR"),
    "x1-crc8": (8, "DMA ERROR"),
    "x1-owner": (3, "DMA OWNER"),
    "x1-stuck": (4, "DMA STOP"),
    "x1-late": (8, "DMA LATE"),
}
DIFF = {
    "x1-pass1": "DMA VARIES",
    "x1-pass2": "DMA VARIES",
    "x1-hole": "DMA VARIES",
    "x1-dma": "DMA PIO DIFF",
    "x1-pio": "DMA PIO DIFF",
    "x1-all": "STABLE CRC",
}
DENSE = p18.DENSE + tuple(DIFF)
PASS = p18.PASS
STOP = p18.STOP | {case: (43, 0, reason) for case, reason in DIFF.items()}
EARLY = p18.EARLY | {k: v for k, (_, v) in READ_FAULTS.items()}


def require(ok, detail):
    if not ok:
        raise ValueError(f"QX1 mismatch: {detail}")


def differences(a, b):
    return [i + 1 for i in range(32) if a[i * 512 : (i + 1) * 512] != b[i * 512 : (i + 1) * 512]]


def panel(case, dense=False, disk=None):
    if disk is None:
        disk = p18.model(case, dense)
    (target,) = struct.unpack_from("<I", disk, len(disk) - 512 + 88)
    first = bytearray(disk[-p18.TABLE - 512 : -512])
    second = first.copy()
    if case == "x1-pass1":
        first[0] ^= 1
    elif case == "x1-pass2":
        second[-4] ^= 1
    elif case == "x1-hole":
        second[13312:13376] = bytes(i ^ 255 for i in first[13312:13376])
    elif case in ("x1-dma", "x1-all"):
        first[6144] ^= 1
        second[6144] ^= 1
    if case in ("x1-pio", "x1-all"):
        disk = bytearray(disk)
        disk[-p18.TABLE - 512 + 6144] ^= 1
    different = differences(first, second)
    phase, _, reason = STOP.get(case, (43, 0, "READ ONLY"))
    want = p18.panel(case, dense, disk)
    want[0] = want[0].replace("A05P18", "A05QX1")
    valid = int(phase >= 40 and zlib.crc32(first) == target)
    want[0] += f" N8 W{len(different)} L{min(different, default=0)} V{valid}"
    samples = [bytearray(disk[-p18.TABLE - 512 : -512]) for _ in range(3)]
    if case.startswith("s18-flip"):
        step = int(case[8:])
        if step < 40:
            samples[min(step - 6, 2)][-4 if step <= 7 else (40 - step) * 512 - 4] ^= 1
    each = [len(differences(first, s)) if phase >= 40 else 0 for s in samples]
    want[1] += f" A{each[0]} B{each[1]} T{each[2]}"
    want[3] = reason
    return want


def check(
    case,
    level,
    lines,
    counters,
    dma,
    clock,
    side,
    path_mask,
    pll_reads,
    rejected,
    *,
    dense=False,
    disk=None,
    scsi=False,
):
    require(not scsi, "wrong test")
    restoration = case in ("restore-addr", "restore-ctrl", "restore-cfg")
    if rejected or (case in p18.EARLY and not restoration):
        p16.check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads, rejected)
        return
    magic, bad, ext, reads, window, words, cfg, blocks = counters
    starts, stops, ctrl, state, address, busy = dma
    first, writes, on, off, gates, polls = clock
    require(magic == 0xA0550001 and not bad and first == 0x02200199 and not gates, counters)
    require(window == 802 and on == 1 and polls > 0 and writes > 0, clock)
    preflight = 50 * 2**20 + 512 * (1 + 3 + 32 + 2 + 16)
    if restoration or case in READ_FAULTS:
        n, reason = READ_FAULTS.get(case, (8, "DMA RESTORE"))
        done = n - int(case in ("x1-crc1", "x1-crc8"))
        require(side == [0, 0, 0] and (path_mask, pll_reads) == (63, 4), (side, path_mask, pll_reads))
        event = "00008108" if case in ("x1-crc1", "x1-crc8") else "00003148"
        back = int(not restoration and case != "x1-stuck")
        require(
            lines == [
                "A05QX1 122142720 H01 T57 R8 L0A C02200199 P0101 G0 V1 DMA",
                "STOP  " + reason,
                "CFG 02200199  MODE 1 CKPDN 0 RST 0 CKSTB 1",
                f"CMD18 EVT {event} R1 00000900 SET 1 BACK {back}",
            ],
            lines,
        )
        require(
            starts == stops == 417 + n
            and (ext, reads, words * 4) == (1, 808 + n, preflight + 4096 * done),
            (dma, counters),
        )
        if restoration or case == "x1-stuck":
            require(not off and cfg == first ^ 10 and blocks == 8, (clock, counters))
            changed = (ctrl != 0x3400, state != 0x2000, address != 0x51234560, bool(busy))
            require(
                changed
                == tuple(
                    case in (key, "x1-stuck")
                    for key in ("restore-ctrl", "restore-cfg", "restore-addr", "")
                ),
                dma,
            )
        else:
            require(
                off
                and cfg == first
                and blocks == 7
                and tuple(dma[2:]) == (0x3400, 0x2000, 0x51234560, 0),
                (dma, counters, clock),
            )
        return
    require(case in PASS or case in STOP, case)
    step, _, reason = STOP.get(case, (43, 0, "READ ONLY"))
    expected = panel(case, dense, disk)
    require(lines == expected, (case, expected, lines))
    require(
        starts == stops == 425 and (ctrl, state, address, busy) == (0x3400, 0x2000, 0x51234560, 0), dma
    )
    halted = case in p18.HALTED
    restored = not halted and case != "undo"
    require(
        off == int(not halted)
        and cfg == first | (0 if restored else 2)
        and blocks == (p18.STAGES[step - 1] if halted else 7),
        (clock, counters),
    )
    complete = case in PASS or case in ("undo", "pll-change-after")
    finish = complete or reason in (
        "STABLE CRC",
        "READ VARIES",
        "GPT DIFF",
        "FINAL STATE",
        "DMA VARIES",
        "DMA PIO DIFF",
    )
    snapshots = 12 if finish else 4 if case in ("irq-again", "bus-change") else 8
    require(side == [step, snapshots, int(case != "irq-again")], side)
    require((path_mask, pll_reads) == ((511, 6) if complete else (63, 4)), (path_mask, pll_reads))
    count = 55 if case.startswith("s18-") else 50 if case == "compact" else 128
    expected_bytes = preflight + 512 * (
        (count + 3) // 4 - 32 + 64 + sum(p18.STAGES[: step - int(halted)])
    )
    require(
        (ext, reads, words * 4) == (1 + int(step > 0), 816 + max(0, step - 1), expected_bytes),
        (counters, expected_bytes),
    )
