"""Exercise every free A05 EFI word after exit, exclusively in isolated Linux QEMU."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, DTB_ADDRESS, FIXTURES, KERNEL_ADDRESS, SIZE as FB_SIZE,
                                     TIMEOUT, machine_args, verify_handoff, write_entry)
from check_phone_shell import launch_handoff, prepare_shell, talk
from exit_report import inspect_exit, verify_exit
from expanded_memory import add_ram_shape, expected_map
from inspect_fd import inspect_fd
from memory_report import PAGE, read_inventory
from qemu_monitor import monitor
from qemu_signals import (RAM_FILL, RAM_MISMATCH, RAM_VERIFIED, RAM_WAIT, verify_trace,
                          wait_for_marker)
from shell_fixture import HEIGHT, make_console
from shell_output import check_shell_map

START = 0x40000000
SIZE = 4 << 30
MASK = 0xA53C69F07E128BD4
MAILBOX = struct.Struct("<8s7Q")
WORD = struct.Struct("<Q")
DEVICE_ERROR = (1 << 63) | 7


def spans(records):
    free = sorted((a, b) for a, b, kind in records if kind == 7)
    last = START
    high = total = 0
    for a, b in free:
        if a < last or b <= a or b > START + SIZE or a % PAGE or b % PAGE:
            raise ValueError("Invalid conventional region")
        last = b
        total += b - a
        high += max(0, b - max(1 << 32, a))
    if not 0 < high < total <= SIZE:
        raise ValueError("Expected conventional RAM on both sides of 4 GiB")
    return free, total, high


def protected_spans(regions):
    """Include LK holes even if /memory lists only the unreserved banks."""
    allowed = [(a, b) for a, b, excluded in regions if not excluded]
    allowed.append((BASE, BASE + FB_SIZE))  # The screen is checked byte for byte.
    last = START
    protected = []
    for a, b in sorted(allowed):
        if not last <= a < b <= START + SIZE:
            raise ValueError("Unexpected screen or system memory overlap")
        if last != a:
            protected.append((last, a))
        last = b
    if last < START + SIZE:
        protected.append((last, START + SIZE))
    return protected


def fingerprint(fd, ranges):
    digest = hashlib.sha256()
    for a, b in ranges:
        while a < b:
            n = min(b - a, 4 << 20)
            data = os.pread(fd, n, a - START)
            if len(data) != n:
                raise ValueError("Short protected memory read")
            digest.update(data)
            a += n
    return digest.digest()


def mailbox(fd, block, stage, command):
    offset = block - START + PAGE - MAILBOX.size
    if block % PAGE or not 0 <= offset <= SIZE - MAILBOX.size:
        raise ValueError("Invalid report page")
    data = os.pread(fd, MAILBOX.size, offset)
    if len(data) != MAILBOX.size:
        raise ValueError("Short report read")
    signature, state, gate, *counts = MAILBOX.unpack(data)
    if (signature, state, gate) != (b"A05RW001", stage, command):
        raise ValueError(f"Bad RAM test handshake: {signature!r}, stage {state}, command {gate}")
    return offset, counts


def write_word(fd, offset, value):
    if offset % 8 or not 0 <= offset <= SIZE - 8 or os.pwrite(fd, WORD.pack(value), offset) != 8:
        raise ValueError("Failed to set the virtual RAM test word")


def compare(host, path, phase, free, total):
    ranges = "".join(f"{a:x} {b:x}\n" for a, b in free)
    result = subprocess.run([host, path, phase], input=ranges, text=True, stdout=subprocess.PIPE,
                            check=True, timeout=90)
    if int(result.stdout) != total:
        raise ValueError("Host did not read all conventional bytes")


def exercise(qemu, endpoint, trace, fixture, level, pitch, host, ram, inject):
    regions = expected_map(fixture, KERNEL_ADDRESS, DTB_ADDRESS)
    banks, declared = read_inventory(fixture)
    fd = ram.fileno()
    with monitor(qemu, endpoint, time.monotonic() + TIMEOUT) as (command, read_word):
        if b"Galaxy A05  SM-A055M" not in talk(qemu, trace):
            raise RuntimeError("Missing the A05 Shell")
        shell, usable, reserved = check_shell_map(talk(qemu, trace, b"memmap"), regions)
        launch_handoff(qemu, trace, b" -ramtest")

        def stop_at(expected):
            wait_for_marker(qemu, trace, expected, time.monotonic() + 180)
            command("stop")
            pcs = verify_trace(trace, expected)
            verify_handoff(command, read_word, endpoint, fixture, level, "ramtest")
            if read_word(BASE + pitch * HEIGHT) != CANARY:
                raise ValueError("The guest wrote past the screen inside the framebuffer reservation")
            if expected == RAM_WAIT and read_word(BASE - 4) != CANARY:
                raise ValueError("The guest wrote below the screen before the test")
            status = DEVICE_ERROR if expected == RAM_MISMATCH else 0
            block, records, _, _ = inspect_exit(command, endpoint, fixture, regions, pcs, pitch,
                                                 False, status)
            return block, records, pcs

        # Cross-check the entire EFI map before granting write access. The
        # report itself must be loader data outside every tested interval.
        block, records, _ = stop_at(RAM_WAIT)
        free, total, high = spans(records)
        protected = protected_spans(regions)
        if sum(b - a for a, b in protected) + FB_SIZE + usable != SIZE:
            raise ValueError("Inconsistent excluded memory count")
        initial = fingerprint(fd, protected)
        screen = os.pread(fd, FB_SIZE, BASE - START)
        if len(screen) != FB_SIZE:
            raise ValueError("Short framebuffer read")
        # The word directly below the framebuffer is conventional RAM. It
        # must change like every other free word. Check the entire reserved
        # surface separately, including the unused trailing space.
        def check_protected(success=False):
            if fingerprint(fd, protected) != initial:
                raise ValueError("The RAM test changed a protected range")
            current = os.pread(fd, FB_SIZE, BASE - START)
            first, last = (pitch * 96, pitch * 112) if success else (0, 0)
            if current[:first] != screen[:first] or current[last:] != screen[last:]:
                raise ValueError("Unexpected change to the framebuffer reservation")

        offset, counts = mailbox(fd, block, 1, 0)
        if any(counts) or usable + reserved != declared or not 0 < total <= usable:
            raise ValueError("Unexpected initial memory accounting")
        print(f"EL{level}: {len(free)} free regions, {total} bytes, {high} above 4 GiB.", flush=True)
        write_word(fd, offset + 16, 1)
        command("cont")
        if stop_at(RAM_FILL)[:2] != (block, records):
            raise ValueError("Map changed during the first pass")
        check_protected()
        if mailbox(fd, block, 2, 1)[1] != [total, 0, 0, 0, 0]:
            raise ValueError("Incomplete first pass")
        compare(host, ram.name, "first", free, total)
        address = free[-1][1] - 8
        value = address ^ MASK
        if read_word(address) != value & 0xffffffff:
            raise ValueError("QMP and host disagree on the highest word")
        if inject:
            # Only inside the private disposable RAM file, while QEMU is
            # stopped and the last conventional word has been verified.
            write_word(fd, address - START, value ^ 1)
        write_word(fd, offset + 16, 2)
        command("cont")
        block2, records2, pcs = stop_at(RAM_MISMATCH if inject else RAM_VERIFIED)
        check_protected(not inject)
        if (block2, records2) != (block, records):
            raise ValueError("The guest modified its own map")
        _, counts = mailbox(fd, block, 4 if inject else 3, 2)
        if inject:
            written, read, failed, expected, actual = counts
            if (failed, expected, actual) != (address, value, value ^ 1) or not (
                    0 < read <= total and written == total + read - 8):
                raise ValueError("Guest did not locate the injected bit flip")
            print(f"EL{level}: detected the injected one-bit error at {address:#x}.", flush=True)
            return {"entry_el": level, "injected_bit_detected_at": hex(address)}
        if counts != [total * 2, total * 2, 0, 0, 0]:
            raise ValueError("Incomplete guest passes")
        compare(host, ram.name, "inverse", free, total)
        verify_exit(command, endpoint, fixture, regions, pcs, pitch, False)
        print(f"EL{level}: {total // 8} words verified twice by the guest and the host. "
              f"Coverage {total / 2**20:.3f} MiB.", flush=True)
        return {"entry_el": level, "banks": banks, "declared_bytes": declared,
                "shell_available_bytes": shell, "shell_total_bytes": usable,
                "conventional_regions": len(free), "tested_bytes": total,
                "tested_pages": total // PAGE, "tested_words": total // 8,
                "tested_bytes_above_4gib": high, "last_word": hex(address),
                "guest_bytes_written": counts[0], "guest_bytes_read": counts[1],
                "host_bytes_compared": 2 * total, "mismatches": 0,
                "protected_bytes_checked": SIZE - usable, "includes_framebuffer_check": True}


def run(directory, firmware, board, model, shape, inject):
    prefix, machine, fixture = prepare_shell(directory, board, model, shape)
    pitch = make_console(fixture)
    entry = directory / "entry.bin"
    host = directory / "read-guest-ram"
    subprocess.run(["cc", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror",
                    FIXTURES / "read-guest-ram.c", "-o", host], check=True)
    tests = []
    for level, active in ((1, prefix), (2, b"")):
        write_entry(entry, prefix=active)
        endpoint = directory / f"qmp-ram-{level}"
        trace = endpoint.with_suffix(".log")
        args = machine_args(model, firmware, fixture, machine, entry, level, len(active),
                            endpoint, trace, (BASE - 4, BASE + pitch * HEIGHT), "stdio")
        # Delete the private backing file and its directory after each run.
        with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp, (Path(tmp) / "ram").open("x+b") as ram:
            ram.truncate(SIZE)
            args[args.index("-machine") + 1] += ",memory-backend=a05ram"
            args += ["-object", f"memory-backend-file,id=a05ram,size=4G,share=on,mem-path={ram.name}"]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as qemu:
                try:
                    tests.append(exercise(qemu, endpoint, trace, fixture, level, pitch, host, ram, inject))
                finally:
                    qemu.terminate()
    return tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", nargs="?", type=Path)
    parser.add_argument("--a05-emulator", type=Path, required=True)
    parser.add_argument("--inject", action="store_true", help="Deliberately change one high guest RAM bit")
    parser.add_argument("--report", type=Path, help="Write checked counters to a new JSON file")
    args = parser.parse_args()
    image = args.firmware.resolve(strict=True)
    if inspect_fd(image.read_bytes()).profile != "qemu-shell":
        parser.error("Expected the QEMU-only A05_LAB_SHELL.fd")
    if shutil.disk_usage("/dev/shm").free < SIZE:
        parser.error("Need 4 GiB of free Linux shared memory")
    if args.report and args.report.exists():
        parser.error("Report must have a new name")
    with tempfile.TemporaryDirectory() as tmp:
        tests = run(Path(tmp), image, args.dtb, args.a05_emulator.resolve(strict=True),
                    args.ram_shape, args.inject)
    if args.report:
        with args.report.open("x", encoding="utf-8") as output:
            json.dump({"profile": "qemu-shell", "firmware_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                       "ram_shape": args.ram_shape, "injected_error": args.inject,
                       "hardware_test": False, "tests": tests}, output, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
