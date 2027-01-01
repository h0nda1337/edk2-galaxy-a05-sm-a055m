"""Inject reproducible timer faults after the synthetic UEFI handoff in QEMU."""

import argparse
import json
from pathlib import Path
import tempfile

from decode_msdc_timer import extract, records
from run_windows_handoff import build, check, check_overlay, execute, prepare, run, sha

SCENARIOS = (
    "start",
    "sample",
    "backwards",
    "one_second",
    "frozen",
    "final_sample",
    "final_backwards",
    "final_second",
    "large_gap",
    "one_tick_early",
    "partial",
    "final_one_tick_back",
)


def expected(tx, i):
    cause = {
        1: "start_query",
        2: "sample_query",
        3: "before_start",
        4: "deadline",
        5: "poll_limit",
        6: "sample_query",
        7: "before_start",
        8: "deadline",
        9: "deadline",
        11: "deadline",
        12: "before_start",
    }[i]
    delta = {3: 100, 4: 1000000, 7: 100, 8: 1000000, 9: 16777215, 11: 1000000, 12: 0}.get(i)
    return dict(
        direction="write" if tx else "read",
        cause=cause,
        poll=131072 if i == 5 else 64 if i == 11 else 0 if i < 6 else 32,
        remaining=4096 if i < 6 else 57344 if i == 11 else 0,
        observed_events=None if i in (1, 5) else 0x108 if i < 6 or i == 11 else 0x1108,
        absolute_delta_us=delta,
        saturated=i == 9,
    )


def counters(tx, i):
    complete = i >= 6 and i != 11
    size = 8192 if i == 11 else 4096 if complete else 0
    return dict(
        commands=6 + int(i != 1),
        read_bytes=34304 + (0 if tx else size),
        writes=int(tx and complete),
        write_bytes=4096 if tx and complete else 0,
        flushes=int(tx and i == 10),
        ntfs_sectors=0 if tx or i == 1 else 128 if i == 11 else 8,
        errors=0,
    )


def test(folder, emu, elf, tx, i):
    folder.mkdir(mode=0o700)
    base = prepare(folder, "good", True)
    original = sha(base)
    log = execute(folder, emu, elf, base, True, "good", 0, timer=(int(tx) << 8) | i)
    actual = records(log)
    good = i == 10
    want = counters(tx, i)
    check(
        actual[-1][0] == (0x544D5200 if good else 0x544D5205) and actual[-1][1] == tuple(want.values()),
        "Terminal state",
    )
    if good:
        check(not any(k >> 24 in (0xD1, 0xD2, 0xD3) for k, _ in actual), "Spurious timeout")
        row = dict(success=want)
    else:
        row = extract(log)
        check(
            row["timer"] == expected(tx, i) and row["at_stop"] == want, f"Wrong cause or progress {row}"
        )
    # The model may have committed the transfer before the final query
    # failed. Compare the entire logical disk, even on an error completion.
    if want["writes"]:
        run(
            folder,
            "qemu-io",
            "-f",
            "qcow2",
            "-c",
            f"write -qP 0x6d {567296 * 512} 4096",
            "expected.qcow2",
        )
    check_overlay(folder, False)
    check(sha(base) == original, "Base image changed")
    return row


def matrix(emulator):
    emu = emulator.resolve(strict=True)
    cases = {}
    with tempfile.TemporaryDirectory(prefix="a05-timer-") as name:
        root = Path(name).resolve()
        elf = build(root, True, timing=True)
        for tx in (False, True):
            for i, label in enumerate(SCENARIOS, 1):
                key = ("write_" if tx else "read_") + label
                cases[key] = test(root / key, emu, elf, tx, i)
    return dict(
        profile="LABM0002",
        hardware_test=False,
        windows_guest=False,
        test="Freestanding ARM64 guest with injected counter values and disposable QCOW2",
        runs=len(cases),
        timer_stops=sum("timer" in v for v in cases.values()),
        cases=cases,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--overlay", type=Path, required=True)
    print(json.dumps(matrix(cli.parse_args().overlay), indent=2))
