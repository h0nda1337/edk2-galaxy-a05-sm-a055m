"""Drive the native A05 lab Shell through PL011 and inspect its GOP via QMP."""

import argparse
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, CPU, DTB_ADDRESS, FIXTURES, KERNEL_ADDRESS,
                                     TIMEOUT, configure_case, machine_args, make_fixture, run_case,
                                     verify_handoff, write_entry)
from check_phone_services import check_board_model, put
from expanded_memory import add_ram_shape, expected_map
from exit_report import verify_exit
from memory_report import read_inventory, verify_memory
from qemu_monitor import monitor
from qemu_signals import HANDOFF, RETRY, SHELL, read_trace, verify_trace, wait_for_marker
from shell_fixture import HEIGHT, INVALID, make_console
from shell_output import ANSI, check_shell_map, save_png, scanout

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inspect_fd import inspect_fd


def talk(qemu, trace, line=b"", until=b"Shell> "):
    if line:
        qemu.stdin.write(line + b"\r")
        qemu.stdin.flush()
    deadline = time.monotonic() + TIMEOUT
    data = bytearray()
    while True:
        if qemu.poll() is not None or time.monotonic() >= deadline or len(data) > 65536:
            read_trace(trace, True)
            raise RuntimeError(f"Shell did not finish {line!r}, last output {data[-180:]!r}")
        if not select.select([qemu.stdout], [], [], 0.25)[0]:
            if trace.exists():
                read_trace(trace, True)
            continue
        chunk = os.read(qemu.stdout.fileno(), 8192)
        if not chunk:
            raise RuntimeError("Unexpected end of serial stream")
        data.extend(chunk)
        if until in data:
            return ANSI.sub(b"", data)


def capture(command, endpoint, stride):
    dump = endpoint.with_suffix(".bgrx")
    command("pmemsave", {"val": BASE, "size": HEIGHT * stride, "filename": str(dump)})
    return scanout(dump.read_bytes(), stride)


def launch_handoff(qemu, trace, option):
    mapping = talk(qemu, trace, b"map -r")
    if b"FS0:" not in mapping or b"Fv(A9C4BEEF-8670-4B9D-99C9-E0FCA5D26909)" not in mapping:
        raise RuntimeError(f"Firmware file system not mapped: {mapping!r}")
    if not re.search(rb"\s+r\s+[\d,]+\s+A05Handoff\.efi\b", talk(qemu, trace, rb"ls fs0:\A05Handoff.efi")):
        raise RuntimeError("Read-only handoff application missing from FS0")
    line = rb"fs0:\A05Handoff.efi" + option
    talk(qemu, trace, line, b"A05 loader  Leaving UEFI boot services.")


def exercise(qemu, endpoint, trace, fixture, level, case, stride, shot):
    regions = expected_map(fixture, KERNEL_ADDRESS, DTB_ADDRESS)
    banks, declared = read_inventory(fixture)
    with monitor(qemu, endpoint, time.monotonic() + TIMEOUT) as (command, read_word):
        welcome = talk(qemu, trace)
        header = f"RAM  {banks} banks   {declared >> 20} MiB described".encode()
        if header not in welcome or b"Galaxy A05  SM-A055M" not in welcome:
            raise RuntimeError(f"Unexpected console banner: {welcome!r}")
        if case in ("exit", "retry"):
            retry = case == "retry"
            launch_handoff(qemu, trace, b" -retry" if retry else b"")
            expected = RETRY if retry else HANDOFF
            wait_for_marker(qemu, trace, expected, time.monotonic() + TIMEOUT)
            command("stop")
            pcs = verify_trace(trace, expected)
            verify_handoff(command, read_word, endpoint, fixture, level, case)
            if any(read_word(addr) != CANARY for addr in (BASE - 4, BASE + stride * HEIGHT)):
                raise RuntimeError("Post-exit buffer overflow")
            result = verify_exit(command, endpoint, fixture, regions, pcs, stride, retry)
            print(f"QEMU {CPU} EL{level} {case}: ExitBootServices, {result}")
            if shot:
                save_png(shot, capture(command, endpoint, stride))
            return None
        if not re.search(rb"Col\s+80 Row\s+50\s+\*", talk(qemu, trace, b"mode")):
            raise RuntimeError("UEFI did not select the common 80x50 console mode")
        if b"\r\nA05 console ready\r\n" not in talk(qemu, trace, b"echo A05 console ready"):
            raise RuntimeError("The Shell did not execute echo")
        command("stop")
        first = capture(command, endpoint, stride)
        command("cont")
        available, total, blocked = check_shell_map(talk(qemu, trace, b"memmap"), regions)
        version = talk(qemu, trace, b"ver")
        if (b"UEFI Interactive Shell v2.2" not in version or
                b"UEFI v2.70 (A05 EDK II, 0x00000001)" not in version):
            raise RuntimeError(f"Unexpected Shell version: {version!r}")
        talk(qemu, trace, b"exit 0", b"A05 BDS  Shell returned successfully.")
        wait_for_marker(qemu, trace, SHELL, time.monotonic() + TIMEOUT)
        command("stop")
        pcs = verify_trace(trace, SHELL)
        verify_handoff(command, read_word, endpoint, fixture, level, case)
        verify_memory(command, endpoint, fixture, 0x6e000000, regions, pcs.values())
        if any(read_word(addr) != CANARY for addr in (BASE - 4, BASE + stride * HEIGHT)):
            raise RuntimeError("GOP buffer overflow")
        last = capture(command, endpoint, stride)
        if sum(a != b for a, b in zip(first, last)) < 200:
            raise RuntimeError("Serial console progressed without corresponding GOP activity")
        if shot:
            save_png(shot, last)
        print(f"QEMU {CPU} EL{level} {case}: Shell 2.2, GOP 720x1600 stride {stride}, "
              f"memmap {available / 2**20:.3f} MiB available, {total / 2**20:.3f} MiB total, "
              f"{blocked / 2**20:.3f} MiB reserved. Application exit verified.")
        return last


def prepare_shell(directory, board, model, ram_shape):
    prefix = check_board_model(directory, model)
    machine = directory / "machine.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                    FIXTURES / "a05m-base.dts"], check=True)
    template = directory / "template.dtb"
    make_fixture(board or machine, template, ram_shape)
    put(template, "/serial@11002000", "status", "disabled", kind="s")
    return prefix, machine, template


def run(directory, firmware, board, model, shot, interactive, handoff_shot, ram_shape="mblocks"):
    prefix, machine, template = prepare_shell(directory, board, model, ram_shape)
    entry = directory / "entry.bin"
    fixture = directory / "shell.dtb"
    cases = ("native",) if interactive else ("native", "padded", "exit", "retry", *INVALID)
    for level in (1, 2):
        active = prefix if level == 1 else b""
        write_entry(entry, prefix=active)
        normal = None
        for case in cases:
            shutil.copyfile(template, fixture)
            stride = make_console(fixture, "padded" if case == "retry" else case)
            if case in INVALID:
                if case in ("bad-tag", "no-reservation"):
                    configure_case(fixture, case)
                run_case(directory, firmware, fixture, machine, entry, case, level, services=True,
                         reject=True, emulator=model, prefix_size=len(active), expanded=True)
                continue
            endpoint = directory / f"qmp-{case}-{level}"
            trace = endpoint.with_suffix(".log")
            args = machine_args(model, firmware, fixture, machine, entry, level, len(active),
                                None if interactive else endpoint, None if interactive else trace,
                                (BASE - 4, BASE + stride * HEIGHT),
                                "mon:stdio" if interactive else "stdio")
            if interactive:
                print("Serial console on PL011. Press Ctrl-A then X to terminate QEMU.", flush=True)
                subprocess.run(args, check=True)
                return
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as qemu:
                try:
                    output = {"native": shot, "exit": handoff_shot}.get(case) if level == 1 else None
                    pixels = exercise(qemu, endpoint, trace, fixture, level, case, stride, output)
                finally:
                    qemu.terminate()
            trace.unlink()
            if pixels is None:
                continue
            if normal is None:
                normal = pixels
            elif pixels != normal:
                raise ValueError("Changing the GOP pitch changed visible pixels")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--a05-emulator", type=Path, required=True)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--capture", type=Path, help="Save the final EL1 scanout as PNG")
    options.add_argument("--interactive", action="store_true", help="Open one EL1 serial session")
    parser.add_argument("--capture-handoff", type=Path, help="Save the final EL1 post-exit scanout as PNG")
    args = parser.parse_args()
    image = args.firmware.resolve(strict=True)
    if inspect_fd(image.read_bytes()).profile != "qemu-shell":
        parser.error("Expected an A05_LAB_SHELL.fd from --services qemu-shell")
    if args.capture_handoff and (args.interactive or args.capture_handoff == args.capture):
        parser.error("Use separate capture paths in test mode")
    if any(p and p.suffix.lower() != ".png" for p in (args.capture, args.capture_handoff)):
        parser.error("Use a .png destination")
    with tempfile.TemporaryDirectory() as temporary:
        run(Path(temporary), image, args.dtb, args.a05_emulator.resolve(strict=True),
            args.capture, args.interactive, args.capture_handoff, args.ram_shape)


if __name__ == "__main__":
    main()
