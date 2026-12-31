"""Link RELEASE A05 Rounds.obj and PrintLib into a deterministic AArch64 timer replay."""

import argparse
import json
from pathlib import Path
import random
from statistics import median
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_dxe_code import inspect_code, text_info
from compare_emmc_read import LABELS, compare
from inspect_fd import inspect_fd
from qd1_limits import COUNTER, NS, counter_hz, limits

BEGIN, COUNTER_READ, BLOCK, END, PREPARE, COMPARE = range(6)
# Synthetic link fields for timer-only runs, never read from a device.
OBSERVE_HEADER = "A05P14 122142720 H03 T57 R8 L03 C00300083 P0602 G2 V0 X3"
PLL_HEADER = "A05P15 122142720 H03 T57 R8 L0A C00300083 P0101 G0 V1 X3"
HEADERS = {"emmc-observe": OBSERVE_HEADER, "emmc-pll": PLL_HEADER}
PROFILES = {"emmc-gpt": ("Gpt", ""), "emmc-verify": ("Verify", " C33"),
            "emmc-crc": ("Crc", " F33"), "emmc-system": ("System", " S99"),
            "qemu-overlap": ("Overlap", " S99"), "emmc-observe": ("Observe", " S99"),
            "emmc-pll": ("Pll", " S99")}
FAILURES = {"bad-frequency": "READ PLAN", "high-frequency": "READ PLAN",
            "reference": "DMA MISMATCH", "unstable": "UNSTABLE READ", "io": "IO",
            "zero": "TIMING LIMIT", "request": "TIMING LIMIT", "row": "TIMING LIMIT",
            "end": "NO TIME", "rounds": "ROUNDS LIMIT"}


def link(edk2, fd, exe):
    info = inspect_fd(fd.read_bytes())
    if info.profile not in PROFILES or fd.parent.parent.name != "RELEASE_GCC":
        raise ValueError("Use a RELEASE_GCC FD for " + ", ".join(PROFILES))
    version, _ = PROFILES[info.profile]
    arch = fd.parent.parent / "AARCH64"
    dxe = "A05Pkg/Drivers/A05Dxe"
    out = arch / dxe / f"A05Emmc{version}Dxe/OUTPUT"
    inc = edk2 / "MdePkg/Include"
    libs = [arch / f"MdePkg/Library/{name}/{name}/OUTPUT/{name}.lib"
            for name in ("BaseLib", "BasePrintLib", "BaseMemoryLib")]
    driver = f"A05Emmc{version}Dxe"
    code = inspect_code(fd.read_bytes(), info.profile)["text_sections"][driver]
    if code != text_info((out / (driver + ".efi")).read_bytes()):
        raise ValueError("Driver executable differs from the FD")
    defines = ("CLOCK", "DMA", "GPT", "VERIFY", "CRC", "SYSTEM",
               "OBSERVE" if info.profile in HEADERS else "OVERLAP", "PLL")
    enabled = {"Gpt": 3, "Verify": 4, "Crc": 5, "System": 6, "Overlap": 7, "Observe": 7, "Pll": 8}[version]
    flags = ["-DA05_MSDC_" + name for name in defines[:enabled]]
    subprocess.run(["aarch64-linux-gnu-gcc", "-static", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-fshort-wchar", "-std=gnu11", "-ffunction-sections", "-fdata-sections", *flags,
                    "-I", inc, "-I", inc / "AArch64", "-I", ROOT / dxe, "-I", ROOT / "A05Pkg/Include",
                    ROOT / "tests/ReplayRounds.c", out / "Rounds.obj", out / "AutoGen.obj",
                    "-Wl,--gc-sections,--start-group", *libs, "-Wl,--end-group", "-o", exe], check=True)
    return info


def observations(row, index, target, pass_id, rng):
    """Make different rounds supply the three median metrics; shuffle percentile ranks."""
    n = row["count"]
    p = row["p50_ticks"] + (0, -2, 2)[pass_id] + (target == (index, "p50"))
    q = row["p95_ticks"] + (2, 0, -2)[pass_id] + (target == (index, "p95"))
    wall = row["wall_ticks"] + (-4, 4, 0)[pass_id] + (target == (index, "wall"))
    k, l = n // 2, (n * 95 + 99) // 100
    times = [p * 3 // 4] * (k - 1) + [p] + [(p + q) // 2] * (l - k - 1) + [q] + [q + 1] * (n - l)
    if not 0 < p < q or sum(times) >= wall:
        raise ValueError("Infeasible synthetic observation")
    rng.shuffle(times)
    return times, wall


def panel_row(label, values, hz, row):
    # Direct arithmetic on the medians, independent of the C insertion
    # sort, median-of-three and per-pass rounding.
    k, l = {16: (8, 16), 128: (64, 122), 256: (128, 244)}[row["count"]]
    wall = median(w for _, w in values)
    rate = row["size"] * row["count"] * hz // (1000 * wall)
    ns = [-(-median(sorted(t)[p - 1] for t, _ in values) * NS // hz) for p in (k, l)]
    return f"{label} {rate // 1000}.{rate % 1000:03} MB/S P50 {ns[0]} P95 {ns[1]} NS"


def trace(profile, hz, target=None, fault=None, *, recorded=None):
    """Generate every expected timer and Block I/O call, in order, including untimed probes."""
    if recorded is not None and (profile not in HEADERS or target is not None
                                 or fault is not None or len(recorded) != 9):
        raise ValueError("Recorded replay needs nine P14/P15 rows without synthetic faults")
    data, output = bytearray(), []
    rng = random.Random(8191)
    # Include a 64-bit wrap inside the first timed transfer.
    start = 2**64 - 20
    now = start
    staged = profile in ("emmc-system", "qemu-overlap", *HEADERS)

    def event(kind, arg=0, size=0, error=0):
        data.extend(struct.pack("<4Q", kind, arg % 2**64, size, error))

    def finish():
        event(END)
        if fault:
            reason = "TIMED 128K" if staged and fault == "unstable" else FAILURES[fault]
            output.append("STOP " + reason)
        return data, output + ["END"]

    rows = limits(hz)[:3]
    samples = [[], [], []]
    event(BEGIN, {"bad-frequency": 999999, "high-frequency": NS + 1}.get(fault, hz))
    event(COUNTER_READ, start)
    for turn in range(3):
        if profile != "emmc-gpt" or turn:
            fail = fault == "reference" and turn == 1
            event(BLOCK, 0, 4096, 2 if fail else 0)
            if fail:
                return finish()
        for i, row in enumerate(rows):
            output.append(f"1 ROUND {turn + 1}/3  {LABELS[i]}")
            if fault in ("bad-frequency", "high-frequency"):
                return finish()
            if recorded is None:
                times, wall = observations(row, i, target, turn, rng)
            else:
                times, wall = recorded[3*turn + i]
                if (len(times) != row["count"] or type(wall) is not int
                        or not all(type(t) is int and 0 < t <= hz for t in times)
                        or not sum(times) <= wall <= 4*hz or now - start + wall > 12*hz):
                    raise ValueError("Bad replay duration or number of calls")
            samples[i].append((times, wall))
            tick = now
            if staged:
                event(PREPARE, row["count"], row["size"])
            event(COUNTER_READ, tick)
            page = 8191
            for j, delta in enumerate(times):
                page = (page * 1664525 + 1013904223) % 65536
                offset = page * 4096 if i == 2 else j * row["size"]
                event(COUNTER_READ, tick)
                io = fault == "io" and (turn, i, j) == (2, 2, 255)
                corrupt = fault == "unstable" and (turn, i, j) == (2, 1, 0)
                event(BLOCK, offset // 512, row["size"], 1 if io else 2 if corrupt else 0)
                if io:
                    return finish()
                tick += {"zero": 0, "request": hz + 1}.get(fault, delta)
                event(COUNTER_READ, tick)
                if fault in ("zero", "request"):
                    return finish()
                event(COUNTER_READ, now + 4 * hz + 1 if fault == "row" else tick)
                if fault == "row" or (corrupt and not staged):
                    return finish()
            now += 5 * hz + 1 if fault == "end" else wall
            event(COUNTER_READ, now)
            if fault == "end":
                return finish()
            if staged:
                event(COMPARE, row["count"], row["size"])
                if fault == "unstable" and (turn, i) == (2, 1):
                    return finish()
            event(COUNTER_READ, start + 12 * hz + 1 if fault == "rounds" else now)
            if fault == "rounds":
                return finish()
    header = "A05 EMMC 122142720 58.2 GIB HS400 DMA QD1 T57 V00" + PROFILES[profile][1] + " X3"
    if profile in HEADERS:
        header = HEADERS[profile]
    panel = [panel_row(LABELS[i], samples[i], hz, rows[i]) for i in range(3)]
    if profile in HEADERS:
        from audit_emmc_read import audit
        if profile == "emmc-pll":
            panel[0] += " K020F6276"
            panel[1] += " D3 Z512"
            if any(len(line) > 58 for line in panel[:2]):
                output.append("1 STOP  PANEL RANGE")
                return finish()
        panel[2] += f" F{hz:08X}"
        report = audit([header, *panel])
        if (report["counter_hz"] != hz or report["counter_source"] != header[3:6] + " transcript"
                or not report["passes_checks"]
                or (recorded is None and report["meets_read_targets_if_confirmed"] != (target is None))):
            raise ValueError(f"Counter audit failed on the expected panel: {report}")
    verdicts = compare([header, *panel])["rows"]
    failed = [i for i, r in enumerate(verdicts) if not r["meets_read_target"]]
    if recorded is None and failed != ([] if not target else [target[0]]):
        raise ValueError(f"Expected a one-tick change to affect only its own row: {target}")
    output.extend(f"{i + 1} {s}" for i, s in enumerate(panel))
    return finish()


def run(exe, profile):
    hz = counter_hz(json.loads(COUNTER.read_text(encoding="utf-8"))["samples"])
    cases = [(rate, None, None) for rate in (10**6, hz, 62500000, 999999937, NS)]
    cases.extend((hz, (i, key), None) for i in range(3) for key in ("wall", "p50", "p95"))
    cases.extend((hz, None, fault) for fault in FAILURES)
    tests = [trace(profile, *case) for case in cases]
    if profile == "emmc-pll":
        # 16 calls at 100 ms give a 59-column first row with the PLL
        # field. At a slightly lower rate the decimal loses a digit.
        # The firmware must commit all three rows or none of them.
        for ticks, width in ((1_400_000, 58), (1_300_000, 59)):
            timings = [([ticks]*16, ticks*16), ([26000]*128, 26000*128), ([2600]*256, 2600*256)] * 3
            first = panel_row(LABELS[0], timings[::3], 13_000_000, dict(count=16, size=1048576))
            if len(first + " K020F6276") != width:
                raise ValueError("PLL panel boundary fixture changed")
            cases.append(("width", width))
            tests.append(trace(profile, 13_000_000, recorded=timings))
    inputs, expected = zip(*tests, strict=True)
    result = subprocess.run(["qemu-aarch64", exe], input=b"".join(inputs), stdout=subprocess.PIPE,
                            timeout=60, check=True)
    lines = result.stdout.decode("ascii").splitlines()
    for case, want in zip(cases, expected):
        if lines[:len(want)] != want:
            raise ValueError(f"{case}: expected {want}, got {lines[:len(want)]}")
        del lines[:len(want)]
    if lines:
        raise ValueError("Unexpected trailing panel output")
    return len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fd", type=Path, help="RELEASE FD, with sibling AARCH64 build tree")
    parser.add_argument("--edk2", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        exe = Path(d) / "replay"
        info = link(args.edk2, args.fd, exe)
        count = run(exe, info.profile)
        print(f"{info.profile} {info.sha256}: {count} synthetic timer cases passed, no physical I/O")


if __name__ == "__main__":
    main()
