"""Run the short write workload only in a diskless Galaxy A05 QEMU Shell."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, DTB_ADDRESS, KERNEL_ADDRESS, TIMEOUT,
                                     machine_args, verify_handoff, write_entry)
from check_phone_shell import prepare_shell, talk
from expanded_memory import add_ram_shape, expected_map
from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES
from qemu_monitor import monitor
from qemu_signals import SHELL, verify_trace, wait_for_marker
from ram_write_plan import write_plan
from shell_fixture import HEIGHT, make_console
from shell_output import REGION, check_shell_map
from android_read_report import short_reference

APP = rb"fs0:\A05Handoff.efi "
SUCCESS = b"A05 RAM VERIFIED 103809024 BYTES "
FAULT = b"A05 RAM MISMATCH 3 4096 256"


def expected_rows(plan):
    return [f"A05 RAM ROW {n} {size} {count} {pos:08X} {crc:08X}".encode()
            for n, size, count, pos, crc in plan]


def clock_rows(lines):
    """Accept only complete, internally consistent RAM counters. No eMMC score."""
    if len(lines) != 10 or (head := re.fullmatch(rb"A05 RAM HZ ([1-9][0-9]{6,9})", lines[0])) is None:
        raise ValueError("Expected RAM timer header plus nine rows")
    hz = int(head[1])
    if not 10**6 <= hz <= 10**9:
        raise ValueError("Unsupported counter frequency")
    rows = []
    for i, (line, n) in enumerate(zip(lines[1:], (16, 128, 256) * 3, strict=True), 1):
        match = re.fullmatch(rb"A05 RAM T ([1-9])" + rb" ([1-9][0-9]{0,9})"*4, line)
        if not match:
            raise ValueError("Malformed timer row")
        index, wall, p50, p95, flush = map(int, match.groups())
        # A single row supplies both ranks. The first k-1 requests after
        # sorting must have cost at least one tick each.
        k, q = n//2, (95*n+99)//100
        minimum = k - 1 + (q-k)*p50 + (n-q+1)*p95
        if (index != i or not p50 <= p95 <= hz or minimum > min(wall, 4*hz)
                or max(wall, flush) > 5*hz):
            raise ValueError("Impossible RAM timer values")
        rows.append((wall, p50, p95, flush))
    return hz, rows


def exercise(vm, endpoint, trace, tree, level, stride, rows, crc, control, with_link=False, timed=False):
    regions = expected_map(tree, KERNEL_ADDRESS, DTB_ADDRESS)
    normal_cmd, fault_cmd = (b"-qd1clock", b"-qd1clockfault") if timed else (b"-qd1ram", b"-qd1fault")
    observed_hz = None

    def call(option, expected, status):
        nonlocal observed_hz
        output = talk(vm, trace, APP + option)
        lines = [line for line in output.splitlines() if line.startswith((b"A05 RAM", b"A05 SIM"))]
        result = talk(vm, trace, b"echo %lasterror%")
        if timed and option == normal_cmd:
            observed_hz, _ = clock_rows(lines[len(rows):-1])
            lines = [*lines[:len(rows)], *lines[-1:]]
        if lines != expected or re.findall(rb"^(0x[0-9a-fA-F]+)\r?$", result, re.M) != [status]:
            raise ValueError(f"{option}: {lines!r} {result!r}")

    def snapshot():
        if with_link:
            from check_strobe import LINK_LINES
            if control:
                call(b"-linksim invalid", [], b"0x2")
            else:
                call(b"-linksim", LINK_LINES, b"0x0")
        mapping = talk(vm, trace, b"memmap")
        return check_shell_map(mapping, regions)[0], REGION.findall(mapping)

    with monitor(vm, endpoint, time.monotonic() + TIMEOUT) as (command, word):
        if command("query-block") or b"Galaxy A05  SM-A055M" not in talk(vm, trace):
            raise ValueError("Expected a diskless A05 lab Shell")
        if b"Fv(A9C4BEEF-8670-4B9D-99C9-E0FCA5D26909)" not in talk(vm, trace, b"map -r"):
            raise ValueError("Missing firmware volume")
        # Compare with a separate boot that rejects extra arguments before
        # allocation. The Shell itself may acquire BS_Data pages as it runs.
        call(normal_cmd + b" unexpected", [], b"0x2")
        before = snapshot()
        if control:
            call(normal_cmd + b" invalid", [], b"0x2")
        else:
            call(normal_cmd, [*rows, SUCCESS + f"{crc:08X}".encode()], b"0x0")
        normal = snapshot()
        if control:
            call(fault_cmd + b" invalid", [], b"0x2")
        else:
            call(fault_cmd, [*rows[:-1], FAULT], b"0x1B")
        failed = snapshot()
        if command("query-block"):
            raise ValueError("Unexpected disk after the test")
        talk(vm, trace, b"exit 0", b"A05 BDS  Shell returned successfully.")
        wait_for_marker(vm, trace, SHELL, time.monotonic() + TIMEOUT)
        command("stop")
        verify_trace(trace, SHELL)
        verify_handoff(command, word, endpoint, tree, level, "native")
        if any(word(a) != CANARY for a in (BASE - 4, BASE + stride * HEIGHT)):
            raise ValueError("Frame buffer overflow")
        command("quit")
        return (before, normal, failed), observed_hz


def run(directory, fd, emulator, board, shape, plan, crc, with_link=False, timed=False):
    prefix, machine, tree = prepare_shell(directory, board, emulator, shape)
    stride = make_console(tree, "native")
    entry = directory / "entry.bin"
    for level in (1, 2):
        active = prefix if level == 1 else b""
        write_entry(entry, prefix=active)
        snapshots = []
        for control in (True, False):
            endpoint = directory / f"qmp-{level}-{control}"
            trace = endpoint.with_suffix(".log")
            args = machine_args(emulator, fd, tree, machine, entry, level, len(active),
                                endpoint, trace, (BASE - 4, BASE + stride * HEIGHT), "stdio")
            with subprocess.Popen([*args, "-nodefaults"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
                try:
                    maps, hz = exercise(vm, endpoint, trace, tree, level, stride,
                                        expected_rows(plan), crc, control, with_link, timed)
                    snapshots.append(maps)
                    if vm.wait(timeout=5):
                        raise RuntimeError("Emulator did not exit cleanly")
                finally:
                    if vm.poll() is None:
                        vm.terminate()
        if snapshots[0] != snapshots[1]:
            raise ValueError(f"EL{level}: memory descriptors differ from the no-allocation control")
        yield dict(entry_el=level, available_bytes=[s[0] for s in snapshots[1]],
                   maps_equal_to_control=True, disks=0, verified_bytes=99 * 2**20,
                   rejected_request=1200, error="EFI_CRC_ERROR",
                   **({"ram_counter_hz": hz, "timed_rows": 9, "timings_after_fault": 0} if timed else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--a05-emulator", type=Path, required=True)
    parser.add_argument("--with-link", action="store_true",
                        help="Check -linksim before, between and after the two RAM workloads")
    parser.add_argument("--timed", action="store_true",
                        help="Collect raw counter ticks around RAM writes and flushes separately")
    args = parser.parse_args()
    fd = args.firmware.resolve(strict=True)
    info = inspect_fd(fd.read_bytes())
    if info.profile != "qemu-shell" or info.profile in NATIVE_PROFILES:
        parser.error("Use the unpackaged QEMU-only Shell FD")
    model = args.a05_emulator.resolve(strict=True)
    plan, crc = write_plan()
    if [r[1] for r in plan] != [r["size"] for r in short_reference("write")] * 3:
        raise ValueError("Workload differs from One UI")
    with tempfile.TemporaryDirectory() as path:
        runs = list(run(Path(path), fd, model, args.dtb, args.ram_shape, plan, crc, args.with_link, args.timed))
    print(json.dumps(dict(profile=info.profile, fd_sha256=info.sha256, hardware_test=False,
                          ram_shape=args.ram_shape, allocation_test_only=True, runs=runs,
                          **({"link_rehearsals_per_test_boot": 3} if args.with_link else {}),
                          window_crc32=f"{crc:08X}", rows=[s.decode() for s in expected_rows(plan)]), indent=2))


if __name__ == "__main__":
    main()
