"""Check the lab link coordinator against an independent event-by-event oracle."""

import argparse
from collections import Counter
from fractions import Fraction
from math import ceil
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from check_strobe import CORRUPT, DEVICE, TIMEOUT_ERR, UNSUPPORTED, link_model
from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES

INVALID = 2**63 + 2
HOST, WIDTH, TIMING, STATUS, EXT, PAGE = range(1, 7)
SDR, DDR, HS200, HS400 = range(1, 5)
TUNE, STROBE = 21, 8
TOTAL = (31, 392, 104)
PACKET = struct.Struct("<12I")


def fixed_rates(source):
    div = 2 if source <= 400000000 else 4
    fast = source // div
    return fast, fast // 4, fast // 4, div


def script(start, source, timeout, rates=None):
    """Trace low/high clocks, card settings, calibration calls and verification."""
    fast, low, entry, _ = rates or fixed_rates(source)
    events = [(STATUS,), (EXT,), (PAGE,)]
    if entry != low:
        events += [(HOST, DDR, low), (STATUS,)]
    if start == DDR:
        events += [(WIDTH, 2), (HOST, SDR, low), (STATUS,)]
    events += [(TIMING, 2), (HOST, HS200, low), (STATUS,), (HOST, HS200, fast)]
    events += [(TUNE,)] * 392
    events += [(EXT,), (STATUS,), (TIMING, 1), (HOST, SDR, low), (STATUS,),
               (WIDTH, 6), (HOST, DDR, low), (STATUS,), (TIMING, 3), (HOST, HS400, fast)]
    events += [(STROBE,)] * 104
    events += [(STATUS,), (EXT,), (PAGE,), (STATUS,), (HOST, HS400, low),
               (TIMING, 1), (HOST, DDR, low), (STATUS,)]
    if start == SDR:
        events += [(WIDTH, 2), (HOST, SDR, low), (STATUS,)]
    if entry != low:
        events += [(HOST, DDR, entry), (STATUS,)]
    events += [(EXT,), (PAGE,), (STATUS,)]
    steps = cmd = ds = 0
    for event in events:
        code, value, hz = (*event, 0, 0)[:3]
        cmd += int(code == TUNE)
        ds += int(code == STROBE)
        steps += int(code not in (TUNE, STROBE))
        deadline = timeout * 10000 if code in (WIDTH, TIMING) else 0
        yield (code, value, hz, deadline, cmd, ds), (steps, cmd, ds)


def vector(group, start, *, fault=0, at=0, index=0, status=0, counts=TOTAL, restored=False,
           source=400000000, timeout=3, pll=(0, 0, 0), rates=None):
    high, low, entry, div = rates or fixed_rates(source)
    request = PACKET.pack(source, start, timeout, fault, at, index, *pll, high, low, entry)
    result = [status, int(not status or restored), *counts]
    if status:
        result.extend([0]*6)
    else:
        result += [low, high, high, div, 15, 15]
        if not fault:
            for fields, _ in script(start, source, timeout, rates):
                if fields[0] not in (TUNE, STROBE):
                    result.extend(fields)
    return group, request, result


def vectors():
    for start in (SDR, DDR):
        for hz in (291614000, 320000000, 384000000, 400000000, 583228000, 640000000, 768000000, 800000000):
            for limit in (1, 3, 255):
                yield vector("nominal", start, source=hz, timeout=limit)
        for hz in (0, 291613999, 291614002, 400000001, 500000000, 583227999, 583228004, 800000001, 2**32-1):
            yield vector("clock", start, source=hz, status=UNSUPPORTED, counts=(0, 0, 0))
        yield vector("timeout_zero", start, timeout=0, status=UNSUPPORTED, counts=(0, 0, 0))
        for bad in range(17):
            yield vector("input", start, fault=11, index=bad, status=UNSUPPORTED if bad < 14 else INVALID,
                         counts=(0, 0, 0))
        pages = 0
        for at, (fields, seen) in enumerate(script(start, 400000000, 3), 1):
            event = fields[0]
            for fault, status in ((1, TIMEOUT_ERR), (2, DEVICE)):
                yield vector("timeout" if fault == 1 else "warning", start, fault=fault,
                             at=at, status=status, counts=seen)
            if event in (TUNE, STROBE):
                yield vector("calibration_data", start, fault=9, at=at, status=CORRUPT, counts=seen)
                continue
            if pages == 2 or (pages == 3 and event == STATUS):
                yield vector("failed_return", start, fault=12, at=at, index=4095,
                             status=TIMEOUT_ERR, counts=seen)
            for fault in (3, 4, 5, 6, 7, 8):
                if (event == HOST and fault == 4) or (event not in (WIDTH, TIMING) and fault == 8):
                    continue
                yield vector("switch_deadline" if fault == 8 else "acknowledgement", start, fault=fault,
                             at=at, status=TIMEOUT_ERR if fault == 8 else DEVICE, counts=seen)
            if event not in (PAGE, EXT):
                continue
            pages += int(event == PAGE)
            length = 4096 if event == PAGE else 512
            for index in range(length):
                # Flip every position. Leave an advertised byte unwritten on
                # both sides of each cache line and at the write-only field.
                faults = (9, 10) if index % 64 in (0, 63) or index == 183 else (9,)
                for fault in faults:
                    if event == EXT and index == 183:
                        yield vector("write_only_byte", start, fault=fault, at=at, index=index)
                    else:
                        late = event == PAGE and pages == 2
                        tag = "page" if event == PAGE else "ext_csd"
                        yield vector(tag if fault == 9 else "missing_byte", start, fault=fault,
                                     at=at, index=index, status=CORRUPT, restored=late, counts=TOTAL if late else seen)
    for invalid in (0, HS200, HS400, 2**32-1):
        yield vector("initial_mode", invalid, status=UNSUPPORTED, counts=(0, 0, 0))


def pll_rates(pcw, post, entry_div):
    """Independent nominal labels, with every limit checked as a fraction."""
    if not (0 < pcw < 0x3fffff and 0 <= post <= 7 and entry_div in (8, 12)):
        return None
    vco = Fraction(26_000_000 * pcw, 16384)
    if not 1_500_000_000 <= vco <= 3_800_000_000:
        return None
    source = vco / (1 << post)
    entry = source / entry_div
    for d in (2, 4):
        high = source / d
        if 145_807_000 <= high <= 200_000_000 and high / 4 <= entry <= 52_000_000:
            return ceil(high), ceil(high / 4), ceil(entry), d
    return None


def pll_vectors():
    # Boundary values for the descriptor, DDR maximum, and HS400 wire
    # interval. Include every post code, even those with no viable path.
    empty = dict(status=UNSUPPORTED, counts=(0, 0, 0))
    for post in range(8):
        limits = [1_500_000_000, 3_800_000_000]
        limits += [(1 << post) * rate * div for rate in (145_807_000, 200_000_000) for div in (2, 4)]
        limits += [(1 << post) * 52_000_000 * div for div in (8, 12)]
        edges = {n * 16384 // 26_000_000 + offset for n in limits for offset in (-1, 0, 1, 2)}
        edges.update((0, 1, 0x3ffffe, 0x3fffff, 0x400000, 0xffffffff, 0x1713b1, 0xf6276))
        for pcw in sorted(edges):
            for entry in (8, 12):
                pll = pcw, post, entry
                rates = pll_rates(*pll)
                if rates:
                    counts = (35, 392, 104) if rates[1] != rates[2] else TOTAL
                    yield vector("pll_nominal", DDR, source=0, pll=pll, rates=rates, counts=counts)
                else:
                    yield vector("pll_limits", DDR, source=0, pll=pll, **empty)
    for source, mode, pcw, post, d in ((400000000, DDR, 0xf6276, 2, 8),
                                       (400000000, DDR, 0, 0, 8), (400000000, DDR, 0, 2, 0),
                                       (0, SDR, 0xf6276, 2, 8), (0, DDR, 0xf6276, 8, 8),
                                       (0, DDR, 0xf6276, 0xffffffff, 8)):
        yield vector("pll_input", mode, source=source, pll=(pcw, post, d), **empty)
    for d in (0, 1, 4, 7, 9, 11, 13, 16, 0xffffffff):
        yield vector("pll_input", DDR, source=0, pll=(0x1713b1, 2, d), **empty)

    # Simulate loss of acknowledgement at every operation for each of
    # three surviving P14 intervals. Check every host rate and stale reply.
    for pll in ((0xf6276, 2, 8), (0x1713b1, 2, 12), (0x1ec4ec, 3, 8)):
        rates = pll_rates(*pll)
        seq = list(script(DDR, 0, 3, rates))
        middle = [i for i, (f, _) in enumerate(seq, 1) if f[0] == PAGE][1]
        params = dict(source=0, pll=pll, rates=rates)
        yield vector("pll_bad_page", DDR, fault=9, at=middle, index=4095, status=CORRUPT,
                     counts=seq[-1][1], restored=True, **params)
        for at, (fields, seen) in enumerate(seq, 1):
            yield vector("pll_timeout", DDR, fault=1, at=at, status=TIMEOUT_ERR, counts=seen, **params)
            if fields[0] in (TUNE, STROBE):
                continue
            for fault in (3, 5, 6):
                yield vector("pll_state", DDR, fault=fault, at=at, status=DEVICE, counts=seen, **params)
            if at > middle:
                yield vector("pll_failed_return", DDR, fault=12, at=at, index=4095,
                             status=TIMEOUT_ERR, counts=seen, **params)


def replay(fd, edk, directory):
    info = inspect_fd(fd.read_bytes())
    if info.profile != "qemu-shell" or info.profile in NATIVE_PROFILES:
        raise ValueError("Expected the diskless Shell")
    program = directory / "link"
    link_model(fd, edk, program, "ReplayLink.c", "LinkSim.obj", "Hs200.obj", "A05StrobeLib.obj")
    cases = [*vectors(), *pll_vectors()]
    output = subprocess.run(["qemu-aarch64", program], input=b"".join(data for _, data, _ in cases),
                            stdout=subprocess.PIPE, check=True, timeout=300)
    groups = Counter()
    success = restored_error = 0
    for (group, packet, expected), line in zip(cases, output.stdout.splitlines(), strict=True):
        actual = list(map(int, line.split()))
        if actual != expected:
            raise ValueError(f"Link simulation {group} {PACKET.unpack(packet)}: {actual} != {expected}")
        groups[group] += 1
        success += int(actual[0] == 0)
        restored_error += int(actual[0] != 0 and actual[1] == 1)
    return dict(hardware_test=False, profile=info.profile, fd_sha256=info.sha256,
                mode=fd.parent.parent.name, vectors=dict(cases=len(cases), groups=groups,
                success=success, rejected=len(cases)-success, rejected_after_confirmed_return=restored_error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("--edk2", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(replay(args.firmware.resolve(strict=True), args.edk2.resolve(strict=True), Path(tmp)),
                         indent=2))


if __name__ == "__main__":
    main()
