"""Exercise the simulated link with clocks constrained by the P15 photograph."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from audit_emmc_read import audit
from check_link_sequence import (CORRUPT, DDR, EXT, PAGE, TIMING, WIDTH, TIMEOUT_ERR, UNSUPPORTED,
                                 link_model, pll_rates, script, vector)
from check_msdc_pll import interpret
from compare_emmc_read import compare
from inspect_fd import inspect_fd
from read_emmc_photo import read_lines

DATA = Path(__file__).resolve().parents[1] / "docs/results"


def inputs():
    lines = read_lines(DATA / "a05-pll-panel.json")
    panel = audit(lines)
    if compare(lines)["link_observation"]["generic_cmd6_ms"] != 100:
        raise ValueError("Expected ten CMD6 timeout units")
    report = interpret(panel)
    pll = report["pll"]
    if not (panel["passes_checks"] and pll["same_divider"] and pll["vco_in_descriptor_range"]):
        raise ValueError("P15 PLL evidence is missing or ambiguous")
    paths = list(report["conditional_paths"].values())
    if not all(p["ddr52_compatible_source_divisors"] == [8] and p["hs400_ideal_divisors"] == [2]
               for p in paths):
        raise ValueError("Unexpected P15 conditional clock path")
    return pll["pcw"], pll["same_register"]["post_code"], 8


def cases(pll):
    rates = pll_rates(*pll)
    options = dict(source=0, pll=pll, rates=rates, timeout=10)
    seq = list(script(DDR, 0, 10, rates))
    yield vector("nominal", DDR, **options)
    yield vector("excluded_divisor", DDR, source=0, pll=(*pll[:2], 12), timeout=10,
                 status=UNSUPPORTED, counts=(0, 0, 0))
    pages = 0
    for step, (fields, seen) in enumerate(seq, 1):
        yield vector("timeout", DDR, fault=1, at=step, status=TIMEOUT_ERR, counts=seen, **options)
        if fields[0] in (TIMING, WIDTH):
            yield vector("switch_timeout", DDR, fault=8, at=step, status=TIMEOUT_ERR, counts=seen, **options)
        if fields[0] in (EXT, PAGE):
            pages += int(fields[0] == PAGE)
            late = fields[0] == PAGE and pages == 2
            yield vector("different_byte", DDR, fault=9, at=step, index=4095 if fields[0] == PAGE else 511,
                         status=CORRUPT, counts=seq[-1][1] if late else seen, restored=late, **options)


def replay(fd, edk):
    info = inspect_fd(fd.read_bytes())
    if info.profile != "qemu-shell":
        raise ValueError("Only the QEMU Shell build contains the lab coordinator")
    pll = inputs()
    tests = list(cases(pll))
    objects = fd.parent.parent / "AARCH64/A05Pkg/Library/A05StrobeLib/A05StrobeLib/OUTPUT"
    link_digest = hashlib.sha256((objects / "LinkSim.obj").read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as temp:
        exe = Path(temp) / "link"
        link_model(fd, edk, exe, "ReplayLink.c", "LinkSim.obj", "Hs200.obj", "A05StrobeLib.obj")
        result = subprocess.run(["qemu-aarch64", exe], input=b"".join(t[1] for t in tests),
                                stdout=subprocess.PIPE, check=True, timeout=60)
    for number, ((label, _, expected), line) in enumerate(zip(tests, result.stdout.splitlines(), strict=True)):
        actual = list(map(int, line.split()))
        if actual != expected:
            raise ValueError(f"Case {number} {label} did not match: {actual[:11]} vs {expected[:11]}")
    fast, low, entry, divisor = pll_rates(*pll)
    return dict(hardware_test=False, profile=info.profile, fd_sha256=info.sha256,
                build=fd.parent.parent.name, link_sim_obj_sha256=link_digest,
                source="a05-pll-panel.json",
                pcw=pll[0], post_code=pll[1], assumed_entry_divisor=pll[2], assumed_high_divisor=divisor,
                nominal_hz=dict(entry=entry, low=low, high=fast), measured_hz=None,
                vectors=len(tests), groups=Counter(t[0] for t in tests))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fd", nargs="+", type=Path)
    parser.add_argument("--edk2", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps([replay(fd, args.edk2) for fd in args.fd], indent=2))
