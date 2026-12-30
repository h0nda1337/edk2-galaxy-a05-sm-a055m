"""Reproduce saved write, flush and error intervals with the QEMU Shell's RAM-only object."""

import argparse
import hashlib
import json
from pathlib import Path
import random
from statistics import median
import struct
import subprocess
import tempfile

from check_ram_write import FAULT, SUCCESS, clock_rows, run as boot, write_plan
from check_read_replay import RESULTS, to_ticks
from check_rounds import observations
from check_dxe_code import text_info
from inspect_fd import FV_OFFSET, files, inspect_fd, require, unpack_dxe
from package_boot_v4 import NATIVE_PROFILES
from qd1_limits import COUNTER, NS, counter_hz, limits
from qd1_trace import check_intervals, summarize

ROOT = Path(__file__).resolve().parents[1]
NAME = "oneui-trace-write"
ROWS = json.loads((RESULTS / "qemu-ram-write.json").read_bytes())["rows"]
GOOD = SUCCESS + b"7DC8F87F"
MASK = 2**64 - 1
BAD_ECHO, DOWN, ALLOC_FAIL, FREE_FAIL, BAD_GAP, BAD_WINDOW = (1, 2, 4, 8, 16, 32)


def link(fd, edk, exe):
    data = fd.read_bytes()
    info = inspect_fd(data)
    require(info.profile == "qemu-shell" and info.profile not in NATIVE_PROFILES,
            "Only the diskless QEMU Shell build is supported")
    arch = fd.parent.parent / "AARCH64"
    inc = edk / "MdePkg/Include"
    app = "A05Pkg/Applications/Handoff"
    obj = arch / app / "Handoff/OUTPUT"
    _, dxe = files(data[FV_OFFSET:])
    images = [next(p for tag, _, p in parts if tag == 0x10)
              for _, _, parts in files(unpack_dxe(dxe[2]), inner=True)
              if any(tag == 0x15 and p.decode("utf-16le").rstrip("\0") == "A05Handoff"
                     for tag, _, p in parts)]
    require(len(images) == 1 and text_info(images[0]) == text_info((arch / "A05Handoff.efi").read_bytes()),
            "Shell app code does not match the FD")
    libs = [arch / f"MdePkg/Library/{name}/{name}/OUTPUT/{name}.lib"
            for name in ("BaseLib", "BasePrintLib", "BaseMemoryLib", "BaseDebugLibNull")]
    subprocess.run(["aarch64-linux-gnu-gcc", "-static", "-O2", "-std=gnu11", "-fshort-wchar",
                    "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
                    "-I", inc, "-I", inc / "AArch64", "-I", ROOT / app,
                    ROOT / "tests/ReplayRamClock.c", obj / "RamWrite.obj", obj / "AutoGen.obj",
                    "-Wl,--gc-sections,--start-group", *libs, "-Wl,--end-group", "-o", exe], check=True)
    return info


def recorded(hz):
    data = (RESULTS / (NAME + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
    rows = [json.loads(line) for line in data.splitlines()]
    summary = summarize(rows)
    require(summary == json.loads((RESULTS / (NAME + ".json")).read_bytes()) and
            summary["mode"] == "write", "Expected the verified write trace")
    calls, blocks = [], []
    for entry in rows:
        row = entry["row"]
        items = [check_intervals(v, row["size"]) for v in entry["calls"]]
        times = [to_ticks(r["call"], hz) for r in items]
        spans = [to_ticks(r["issue_to_complete"], hz) for r in items]
        wall, sync = (to_ticks(row[k], hz) for k in ("wall_ns", "fdatasync_ns"))
        require(sum(times) <= wall and all(a <= b for a, b in zip(spans, times, strict=True)),
                "Intervals overlap across calls or do not fit their row")
        calls.append((times, wall, sync))
        blocks.append((spans, sum(spans), sync))
    return hashlib.sha256(data).hexdigest(), calls, blocks


def events(records):
    require(len(records) == 9, "Expected nine timed rows")
    ticks, ranks = [], []
    # Force exactly one unsigned wrap during the first transfer.
    now = MASK - 9
    for (times, wall, sync), n in zip(records, (16, 128, 256)*3, strict=True):
        require(len(times) == n and min(times) > 0 and wall >= sum(times) and sync > 0, "Bad row")
        start = now
        ticks.append(now)
        for dt in times:
            ticks.extend((now, now + dt))
            now += dt
        now = start + wall
        ticks.extend((now, now + sync))
        now += sync + 1
        ordered = sorted(times)
        ranks.append((wall, ordered[n//2-1], ordered[(95*n+99)//100-1], sync))
    return [t & MASK for t in ticks], ranks


def margins(ranks, hz):
    require(len(ranks) == 9, "Expected nine verified rows")
    report = []
    for i, goal in enumerate(limits(hz)[3:]):
        n = goal["count"]
        wall, p50, p95, flush = [median(col) for col in zip(*ranks[i::3], strict=True)]
        gaps = dict(rate=(goal["wall_ticks"]-wall)//n, p50=goal["p50_ticks"]-p50,
                    p95=goal["p95_ticks"]-p95)
        report.append(dict(size=goal["size"], calls=3*n, median_wall_ticks=wall, p50_ticks=p50,
                           p95_ticks=p95, separate_flush_ticks=flush, margin_ticks_per_call=gaps,
                           minimum_margin_ticks=min(gaps.values()), limiting=min(gaps, key=gaps.get)))
    return report


def synthetic(hz, late=None):
    # Independent row data with known median ticks. Leave space within the
    # wall for loop overhead and move the three limiting values separately.
    rng = random.Random(8791)
    goals = limits(hz)[3:]
    rows = []
    for turn in range(3):
        for i, goal in enumerate(goals):
            times, wall = observations(goal, i, (i, late), turn, rng)
            rows.append((times, wall, hz + 123 + turn))
    return rows


def encode(hz, flags, ticks):
    return struct.pack("<" + "Q" * (3+len(ticks)), hz, flags, len(ticks), *ticks)


def validate(lines, hz, expected):
    require(lines[:9] == [s.encode() for s in ROWS] and lines[-1:] == [GOOD],
            "RAM verification did not finish")
    freq, measured = clock_rows(lines[9:-1])
    require(freq == hz and measured == expected, "Wrong ranks, counter, wall or flush")
    return margins(measured, hz)


def faults(hz, ticks):
    # (Name, clock, flags, counter prefix, error, page release, expected console)
    for freq, flags, name in ((999999, 0, "slow"), (NS+1, 0, "fast"), (hz, DOWN, "descending")):
        yield name, freq, flags, [], 3, False, []
    yield "allocation", hz, ALLOC_FAIL, [], 9, False, []
    for name, index, value in (
            ("zero", 2, ticks[1]), ("long", 2, ticks[1]+hz+1),
            ("reverse", 3, ticks[2]-1), ("late", 3, ticks[0]+4*hz+1),
            ("short_wall", 33, ticks[32]-1), ("long_wall", 33, ticks[0]+5*hz+1),
            ("zero_flush", 34, ticks[33]), ("long_flush", 34, ticks[33]+5*hz+1)):
        samples = ticks[:index] + [value & MASK]
        if index == 3:
            samples.append((value + 1) & MASK)
        yield name, hz, 0, samples, 18, True, []
    yield "guard", hz, BAD_GAP, ticks[:34], 7, True, []
    rows = [s.encode() for s in ROWS]
    yield "last_echo", hz, BAD_ECHO, ticks, 27, True, [*rows[:-1], FAULT]
    yield "window", hz, BAD_WINDOW, ticks, 33, True, rows
    yield "release", hz, FREE_FAIL, ticks, 7, True, rows


def run(exe, hz):
    digest, calls, spans = recorded(hz)
    data = bytearray()
    cases = []
    for name, rows in [("calls", calls), ("block_span_only", spans),
                       ("exact", synthetic(hz)), ("wall", synthetic(hz, "wall")),
                       ("p50", synthetic(hz, "p50")), ("p95", synthetic(hz, "p95"))]:
        ticks, expected = events(rows)
        data.extend(encode(hz, 0, ticks))
        cases.append((name, "END 0 1 2427", expected, None))

    bad_cases = []
    for name, rate, flags, t, error, release, output in faults(hz, events(calls)[0]):
        bad_cases.append(name)
        data.extend(encode(rate, flags, t))
        cases.append((name, f"END {2**63 + error:x} {int(release)} {len(t)}", None, output))
    # No stale error or timer state after the final release failure.
    data.extend(encode(hz, 0, events(calls)[0]))
    cases.append(("repeat", "END 0 1 2427", events(calls)[1], None))
    proc = subprocess.run(["qemu-aarch64", exe], input=data, stdout=subprocess.PIPE,
                          check=True, timeout=240)
    lines = proc.stdout.splitlines()
    reports = {}
    for name, marker, expected, output in cases:
        end = next((i for i, s in enumerate(lines) if s.startswith(b"END ")), None)
        require(end is not None and lines[end] == marker.encode(), f"Unexpected status for {name}")
        if output is not None:
            require(lines[:end] == output, f"Unexpected output after {name}")
        else:
            result = validate(lines[:end], hz, expected)
            if name in ("calls", "block_span_only"):
                reports[name] = result
            elif name == "repeat":
                require(result == reports["calls"], "Results changed after faults")
            else:
                key = "rate" if name == "wall" else name
                require(all(r["margin_ticks_per_call"] == {k: -int(k == key) for k in ("rate", "p50", "p95")}
                            for r in result), f"Wrong one-tick boundary for {name}")
        del lines[:end+1]
    require(not lines, "Unexpected output after last run")
    return dict(jsonl_sha256=digest, counter_hz=hz, **reports, faults=bad_cases,
                complete_runs=len(cases)-len(bad_cases), expected_stops=len(bad_cases),
                counter_reads_per_success=2427, verified_bytes_per_success=99*2**20,
                successful_repeat_after_faults=True)


def shell_suite(fd, model, board, plan, crc):
    """One test and one matched control per level, tree and RAM layout."""
    trials = {}
    for label, tree in (("model", None), ("board", board)):
        for shape in ("mblocks", "ranks", "contiguous"):
            for timed in ((True, False) if shape == "mblocks" else (True,)):
                with tempfile.TemporaryDirectory() as temp:
                    runs = list(boot(Path(temp), fd, model, tree, shape, plan, crc, with_link=True, timed=timed))
                require([r["entry_el"] for r in runs] == [1, 2], "Missing entry level")
                for r in runs:
                    require(r["maps_equal_to_control"] and r["disks"] == 0 and r["rejected_request"] == 1200
                            and r["verified_bytes"] == 99*2**20 and r["error"] == "EFI_CRC_ERROR",
                            "Bad RAM session")
                    if timed:
                        require(r["timed_rows"] == 9 and r["timings_after_fault"] == 0,
                                "Incomplete timer or timings after CRC error")
                trials[f"{label}-{shape}-{'timed' if timed else 'plain'}"] = [
                    r.get("ram_counter_hz") for r in runs]
    return trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fd", type=Path, nargs="+", help="Shell FD(s) in the DEBUG or RELEASE build tree")
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--a05-emulator", type=Path, help="Also boot the diskless system test matrix")
    parser.add_argument("--board", type=Path, help="Local factory DTB for the system test matrix")
    args = parser.parse_args()
    if bool(args.board) != bool(args.a05_emulator):
        parser.error("Supply both --board and --a05-emulator or neither")
    hz = counter_hz(json.loads(COUNTER.read_bytes())["samples"])
    hashes = {}
    report = None
    for fd in args.fd:
        variant = fd.parent.parent.name.removesuffix("_GCC")
        require(variant in ("DEBUG", "RELEASE") and variant not in hashes, "Unexpected build variant")
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "ram-clock"
            info = link(fd, args.edk2, exe)
            result = run(exe, hz)
        require(report is None or report == result, "Results differ between Shell builds")
        report = result
        hashes[variant] = info.sha256
    data = dict(profile="qemu-shell", firmware_sha256=hashes, hardware_test=False,
                medium="Anonymous RAM with injected timestamps", device_commands=0, replay=report)
    if args.board:
        from concurrent.futures import ThreadPoolExecutor
        plan, crc = write_plan()
        require(crc == 0x7dc8f87f, "Unexpected final window CRC")
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(shell_suite, f, args.a05_emulator.resolve(strict=True),
                                args.board.resolve(strict=True), plan, crc) for f in args.fd]
            matrix = [job.result() for job in jobs]
        require(all(m == matrix[0] for m in matrix), "Different virtual clocks or cases between builds")
        count = len(matrix) * 2
        data["diskless_shell"] = dict(
            levels=[1, 2], clock_hz_by_level_per_build=matrix[0], control_boots=count*len(matrix[0]),
            timed_boots=count*6, untimed_boots=count*2, verified_bytes=99*2**20, late_error_request=1200,
            timings_after_error=0, maps_equal_to_control=True, disks=0, window_crc32=f"{crc:08X}")
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
