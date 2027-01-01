"""Replay the P15 timing hypotheses against AArch64 EDK II objects in userspace."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from check_link_sequence import (
    DDR,
    EXT,
    HOST,
    HS200,
    HS400,
    PAGE,
    SDR,
    STATUS,
    STROBE,
    TIMING,
    TUNE,
    WIDTH,
    pll_rates,
    script,
)
from check_p15_link import inputs
from check_strobe import CORRUPT, CRC, DEVICE, TIMEOUT_ERR, UNSUPPORTED, link_model
from check_strobe import run_shell
from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES

ROOT = Path(__file__).resolve().parents[1]
STOCK = ROOT / "docs/results/a05-msdc-timing.json"
REGISTERS = 7
STEPS = 529
OPEN, CLOSE = 9, 10
PACK = struct.Struct("<5I")
FRAME = struct.Struct("<15I")
OUT = struct.Struct("<Q9I")
OBJECTS = ("TimingSim.obj", "LinkSim.obj", "Hs200.obj", "A05StrobeLib.obj")


def words():
    data = json.loads(STOCK.read_bytes())
    if data["hardware_test"] is not False or data["build"] != "A055MUBUGDZB2":
        raise ValueError("Expected the static SM-A055M report")
    return data


def schedule(n, center):
    # Three complete sweeps, followed by two checks of the margin and
    # a final sample at the selected position.
    return (
        list(range(n))
        + list(reversed(range(n)))
        + [(i * 13 + 7) % n for i in range(n)]
        + [center + x for x in (0, -2, 2, -1, 1, 0, 0, 0)]
    )


def expected_frames(seed, board):
    rate = pll_rates(*inputs())
    fast, low, entry, div = rate
    if div != 2 or low != entry:
        raise ValueError("P15 PLL assumptions no longer fit")
    shape = board["clock"]
    rate_mask = int(shape["field_mask"], 16)
    edge_masks = [int(board["hs200_joint_edges"][k]["mask"], 16) for k in ("iocon", "patch0", "patch2")]
    cmd_mask, data_mask = (int(board["hs200_top"][k], 16) for k in ("top_cmd", "top_control"))
    ds = board["hs400_top"]
    x = seed * 0x9E3779B9 & 0xFFFFFFFF
    initial = [
        0x02200199,
        x,
        x ^ 0xFFFFFFFF,
        x ^ 0xC5A50E6C,
        x ^ 0xACF05001,
        (x ^ 0x80000003) & ~0x4000,
        0x12814,
    ]
    regs = initial.copy()
    cfg = initial[0]
    clock = 1 << shape["output_bit"]
    stable = 1 << shape["stable_bit"]
    regs[0] |= clock
    mode, hz = DDR, entry
    yield (OPEN, mode, hz, 0, 0, 0, 20000, cfg & ~stable, *regs)
    taps = schedule(64, 44)
    centers = schedule(32, 19 if seed & 1 else 14)
    for (event, value, frequency, deadline, nt, ns), _ in script(DDR, 0, 10, rate):
        raw = arg = blocks = gated = 0
        kind = event
        if event == HOST:
            mode, hz = value, frequency
            if mode == DDR:
                if ns:
                    regs = initial.copy()
                bits, divider = 2, 1
            elif mode == HS400:
                bits, divider = 3, int(hz != fast)
            elif mode in (SDR, HS200):
                bits, divider = 0, 2 * int(hz != fast)
            else:
                raise ValueError("Unexpected host transition")
            fields = bits << shape["ckmod_shift"] | divider << shape["ckdiv_shift"]
            if mode == HS400 and hz == fast:
                fields |= int(shape["hs400_div2"], 16)
            regs[0] = cfg & ~rate_mask | fields | clock
            gated = regs[0] & ~(clock | stable)
        elif event in (TIMING, WIDTH):
            raw = 0x386
            arg = int.from_bytes(bytes((3, 183 if event == WIDTH else 185, value, 1)), "big")
        elif event == STATUS:
            raw, arg = 0x8D, 0x10000
        elif event == PAGE:
            raw, arg, blocks = 0x22001092, 1490944, 8
        elif event in (STROBE, EXT):
            raw, blocks = 0x02000888, 1
            if event == STROBE:
                regs[6] = initial[6] & ~int(ds["mask"], 16) | centers[ns - 1] << ds["shift"]
        elif event == TUNE:
            raw, blocks, kind = 0x00800895, 1, 7
            edge = (nt - 1) // 192 if nt <= 384 else 1 - (seed & 1)
            tap = taps[(nt - 1) % 192] if nt <= 384 else taps[nt - 385 + 192]
            for idx, mask in enumerate(edge_masks, 1):
                regs[idx] = initial[idx] & ~mask | edge * mask
            delay = 0x800 + 32 * tap if tap < 32 else 0xFE0 + tap - 32
            regs[4] = initial[4] & ~cmd_mask | delay
            regs[5] = initial[5] & ~data_mask | delay * 4
        else:
            raise ValueError("Unknown logical step")
        yield (kind, mode, hz, raw, arg, blocks, deadline or 20000, gated, *regs)
    yield (CLOSE, mode, hz, 0, 0, 0, 20000, cfg & ~stable, *initial)


def ok(seed):
    fast, low, entry, _ = pll_rates(967916, 2, 8)
    return (0, 1, STEPS, entry, low, fast, fast, 1 - seed % 2, 44, 19 if seed % 2 else 14)


def failure(status, at, back=0):
    return (status, back, at, *([0] * 7))


def cases(frames):
    for seed in range(32):
        yield "margins", (0, 0, 0, seed), ok(seed)
    for i in range(22):
        yield "preconditions", (15, 0, i, 0), failure(UNSUPPORTED, 0)
    for pos, f in enumerate(frames, 1):
        for fault in [2, 3, 4, 5, 6, 7, 8, 9, 11, 12]:
            expected = TIMEOUT_ERR if fault in (2, 4, 12) else DEVICE
            yield "ack", (fault, pos, 0, 0), failure(expected, pos)
        if f[0] not in (7, 8):
            yield "unscored_crc", (13, pos, 0, 0), failure(DEVICE, pos)
        if f[0] == PAGE:
            middle = f[1] == HS400
            for i in range(4096):
                yield (
                    "page_byte",
                    (10, pos, i, 0),
                    failure(CORRUPT, STEPS if middle else pos, int(middle)),
                )
        if f[0] == EXT:
            for i in range(512):
                yield "ext_byte", (10, pos, i, 0), ok(0) if i == 183 else failure(CORRUPT, pos)
        if f[0] in (7, 8) and sum(row[0] == f[0] for row in frames[pos - 1 :]) <= 8:
            yield "lost_margin", (13, pos, 0, 0), failure(CRC, pos)
            for i in range(128 if f[0] == 7 else 512):
                yield (
                    "training_byte",
                    (10, pos, i, 0),
                    ok(0) if f[0] == 8 and i == 183 else failure(CORRUPT, pos),
                )
    for fault, limit, name in [(14, REGISTERS * 4, "omitted_byte"), (1, REGISTERS * 32, "readback_bit")]:
        for pos in range(1, STEPS + 1):
            for i in range(limit):
                yield name, (fault, pos, i, 0), failure(DEVICE, pos)


def trace(exe, seed, expected):
    data = subprocess.check_output(["qemu-aarch64", exe], input=PACK.pack(0, 0, 0, seed, 1), timeout=60)
    if OUT.unpack(data[-OUT.size :]) != ok(seed) or len(data) != STEPS * FRAME.size + OUT.size:
        raise ValueError(f"Baseline failed, seed {seed}")
    rows = data[: -OUT.size]
    for i, (actual, goal) in enumerate(zip(FRAME.iter_unpack(rows), expected, strict=True), 1):
        if actual != goal:
            raise ValueError(f"Frame {i} for seed {seed} differs: {actual} vs {goal}")
    return sha256(rows).hexdigest()


def compare(exe, tests):
    totals = Counter()
    counts = Counter()
    tests = iter(tests)
    while batch := list(islice(tests, 2048)):
        data = b"".join(PACK.pack(*vector, 0) for _, vector, _ in batch)
        output = subprocess.check_output(["qemu-aarch64", exe], input=data, timeout=180)
        for (name, vector, expected), got in zip(batch, OUT.iter_unpack(output), strict=True):
            if got != expected:
                raise ValueError(f"{name} {vector} got {got}, expected {expected}")
            totals[name] += 1
            counts["passed" if not got[0] else ("rejected_after_return" if got[1] else "stopped")] += 1
    return {"cases": sum(totals.values()), "groups": dict(totals), "verdicts": dict(counts)}


def shells(fd, emulator, dtb):
    """Run the register model twice per diskless Shell boot."""
    if inspect_fd(fd.read_bytes()).profile != "qemu-shell" or "qemu-shell" in NATIVE_PROFILES:
        raise ValueError("Expected a lab-only QEMU Shell")
    if sha256(dtb.read_bytes()).hexdigest() != words()["dtb_sha256"]:
        raise ValueError("Use the checked SM-A055M device tree")
    cmd = rb"fs0:\A05Handoff.efi -timing"
    lines = [
        b"A05 SIM REGS 529 DDR 47999985 FAST 191999939 BACK 1",
        b"A05 SIM REJECT TIME EDGE DS PAGE GATE",
    ]
    checks = [(cmd + b" invalid", [], b"0x2"), (cmd, lines, b"0x0"), (cmd, lines, b"0x0")]
    boots = []
    with tempfile.TemporaryDirectory() as tmp:
        for dt in (None, dtb):
            for shape in ("mblocks", "ranks", "contiguous"):
                path = Path(tmp) / str(len(boots))
                path.mkdir()
                runs = list(run_shell(fd, emulator, dt, shape, path, extra_checks=checks))
                if [(r["el"], r["disks"]) for r in runs] != [(1, 0), (2, 0)]:
                    raise ValueError("Missing diskless boot")
                boots.extend(
                    {"shape": shape, "tree": "stock" if dt else "synthetic", "el": r["el"]} for r in runs
                )
    return dict(boots=boots, disks=0, timing_calls_per_boot=2, cases_per_call=6, invalid_argv_per_boot=1)


def replay(fd, edk):
    info = inspect_fd(fd.read_bytes())
    if info.profile != "qemu-shell":
        raise ValueError("Require qemu-shell plus its matching build objects")
    obj = fd.parent.parent / "AARCH64/A05Pkg/Library/A05StrobeLib/A05StrobeLib/OUTPUT"
    refs = {
        line.split()[-1]
        for line in subprocess.check_output(
            ["aarch64-linux-gnu-nm", "-u", obj / "TimingSim.obj"], text=True
        ).splitlines()
        if line.strip()
    }
    if refs != {"A05PlanHs400", "A05SimulateLink", "CompareMem", "CopyMem", "ZeroMem"}:
        raise ValueError(f"Unexpected dependencies: {sorted(refs)}")
    board = words()
    frames = list(expected_frames(0, board))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "timing"
        link_model(fd, edk, exe, "ReplayMsdcTiming.c", *OBJECTS)
        digests = [
            trace(exe, seed, expected_frames(seed, board))
            for seed in (0, 1, 2, 3, 0xDEADBEEF, 0xFFFFFFFF)
        ]
        checks = compare(exe, cases(frames))
    return dict(
        hardware_test=False,
        environment="qemu-aarch64 userspace",
        build=fd.parent.parent.name,
        shell_build_fd_sha256=info.sha256,
        object_sha256={k: sha256((obj / k).read_bytes()).hexdigest() for k in OBJECTS},
        fields_sha256=sha256(STOCK.read_text(encoding="utf-8").encode()).hexdigest(),
        external_symbols=sorted(refs),
        frame_count=len(frames),
        trace_sha256=digests,
        frame_steps=dict(Counter(str(f[0]) for f in frames)),
        simulated_cfg=[f"0x{f[8]:08x}" for f in frames if f[0] in (OPEN, HOST, CLOSE)],
        nominal_hz={"entry": frames[0][2], "high": max(f[2] for f in frames)},
        measured_hz=None,
        checks=checks,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--a05-emulator", type=Path, required=True)
    parser.add_argument("--dtb", type=Path, required=True)
    parser.add_argument("firmware", type=Path, nargs="+")
    args = parser.parse_args()
    reports = []
    for source in args.firmware:
        image = source.resolve(strict=True)
        result = replay(image, args.edk2.resolve(strict=True))
        result["qemu_system"] = shells(
            image, args.a05_emulator.resolve(strict=True), args.dtb.resolve(strict=True)
        )
        reports.append(result)
    print(json.dumps(reports, indent=2))
