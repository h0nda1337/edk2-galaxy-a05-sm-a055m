"""Boot A05 Android or a Debian control through native EDK II in isolated QEMU."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, CPU, DTB_ADDRESS, FIXTURES, KERNEL_ADDRESS,
                                     TIMEOUT, machine_args, make_fixture, run_case, verify_handoff,
                                     write_entry)
from check_phone_services import check_board_model, put, read
from expanded_memory import HARNESS, add_ram_shape, combine, expected_map
from linux_initramfs import prepare_debian
from linux_output import LAST, MAX_SERIAL, PANIC, check_output
from linux_stock import prepare_stock
from memory_report import read_inventory
from qemu_monitor import monitor
from qemu_signals import LINUX, MAX_TRACE, verify_trace
from shell_fixture import HEIGHT, WIDTH, make_console
from shell_output import save_png
from inspect_fd import inspect_fd

LOGS = ("kernel-log", "last-klog", "pmsg-log", "auto-comment", "extra-info", "pcpureg")
EXTRA = "/reserved-memory/secdbg-extra-info"
REJECTED = ("missing-linux", "invalid-linux", "wrong-virt", "wrong-fwcfg", "wrong-gic",
            "wrong-pl011", "no-sec-debug", "no-log", "extra-reservation", "wrong-log",
            "no-map-lk", "no-map-virt", "reused-log", "overlap-log")


def add_node(tree, node):
    subprocess.run(["fdtput", "-c", tree, node], check=True)


def model_tree(directory, vendor, lk):
    # The default dump is padded to 1 MiB, beyond the FD entry at RAM+512 KiB.
    # Keep virt's peripherals. Import only the named memory-only devices.
    tree = directory / "virt.dtb"
    subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dtb", "-o", tree, directory / "model.dtb"],
                   check=True)
    add_node(tree, "/sec_debug")
    for prop, default in (("compatible", "samsung,sec_debug"), ("status", "okay")):
        values = read(vendor, "/sec_debug", prop, "s") if vendor else [default]
        put(tree, "/sec_debug", prop, *values, kind="s")
    add_node(tree, "/reserved-memory")
    for prop in ("#address-cells", "#size-cells", "ranges"):
        put(tree, "/reserved-memory", prop, *read(vendor or lk, "/reserved-memory", prop))
    buffers = []
    for name in LOGS:
        node = "/reserved-memory/secdbg-" + name
        cells = read(vendor or lk, node, "reg")
        if cells != read(lk, node, "reg") or len(cells) != 4 or cells[0] != "0" or cells[2] != "0":
            raise ValueError(f"LK and vendor DTB differ on {node}")
        add_node(tree, node)
        put(tree, node, "reg", *cells)
        values = read(vendor, node, "compatible", "s") if vendor else ["samsung,secdbg-" + name]
        put(tree, node, "compatible", *values, kind="s")
        start = int(cells[1], 16)
        buffers.append((start, start + int(cells[3], 16), False))
    total = sum(b - a for a, b, _ in buffers)
    if tree.stat().st_size > 512 * 1024 or total != 10 << 20:
        raise ValueError("Unexpected model tree or mapped log size")
    return tree, combine(buffers)


def bad_input(lk, virt, case):
    if case == "missing-linux":
        subprocess.run(["fdtput", "-d", lk, HARNESS, "a05,linux-test"], check=True)
    elif case == "invalid-linux":
        put(lk, HARNESS, "a05,linux-test", "1")
    elif case == "wrong-virt":
        put(virt, "/", "compatible", "synthetic,unsupported", kind="s")
    elif case == "wrong-fwcfg":
        put(virt, "/fw-cfg@9020000", "reg", "0", "9021000", "0", "18")
    elif case == "wrong-gic":
        put(virt, "/intc@c000000", "reg", "0", "8000000", "0", "40000", "0", "8040000", "0", "200000")
    elif case == "wrong-pl011":
        put(virt, "/pl011@9000000", "reg", "0", "9000000", "0", "ffc")
    elif case in ("no-sec-debug", "no-log"):
        node = EXTRA if case == "no-log" else "/sec_debug"
        subprocess.run(["fdtput", "-r", virt, node], check=True)
    elif case == "extra-reservation":
        add_node(virt, "/reserved-memory/extra")
    elif case == "wrong-log":
        put(virt, EXTRA, "reg", "0", "47611000", "0", "1df000")
    elif case in ("no-map-lk", "no-map-virt"):
        put(lk if case == "no-map-lk" else virt, EXTRA, "no-map")
    elif case == "reused-log":
        put(lk, EXTRA, "reusable")
    elif case == "overlap-log":
        add_node(lk, "/reserved-memory/other")
        put(lk, "/reserved-memory/other", "reg", "0", "47611000", "0", "1000")
    else:
        raise ValueError(case)


def observe(qemu, trace, serial, deadline, control):
    # Keep the terminal outcome visible. The milestone ends with the first
    # four modules, independently of the later MediaTek-specific panic.
    limit = None
    while True:
        now = time.monotonic()
        if trace.exists() and trace.stat().st_size > MAX_TRACE:
            raise RuntimeError("Excessive QEMU trace")
        if serial.exists() and serial.stat().st_size > MAX_SERIAL:
            raise RuntimeError("Excessive Linux output")
        data = serial.read_bytes() if serial.exists() else b""
        if control and (b"A05-PID1 EFI handoff verified" in data or b"test failed" in data):
            return
        if not control and LAST in data and limit is None:
            limit = now + 1.0
        if PANIC in data or (limit and now >= limit) or b"A05 Linux returned" in data:
            return
        if qemu.poll() is not None or now >= deadline:
            raise RuntimeError("QEMU stopped or timed out before the userspace milestone")
        time.sleep(0.03)


def capture(command, endpoint, stride, shot):
    dump = endpoint.with_suffix(".pixels")
    command("pmemsave", {"val": BASE, "size": HEIGHT * stride, "filename": str(dump)})
    data = dump.read_bytes()
    rows = [data[y:y + WIDTH * 4] for y in range(0, len(data), stride)]
    if len(rows) != HEIGHT or any(len(row) != WIDTH * 4 for row in rows):
        raise ValueError("Short Linux framebuffer capture")
    # The tty1 report uses a green status line, cyan headings and a dark
    # background. The 8x16 console font starts at the top of the screen.
    if (not any(b"\x55\xff\x55" in row for row in rows[22 * 16:23 * 16]) or
            sum(bool(row.strip(b"\0")) for row in rows) < 110):
        raise ValueError("Missing Linux console result on the GOP framebuffer")
    if shot:
        save_png(shot, rows)


def boot(directory, firmware, emulator, payload, lk, virt, entry, level, prefix, buffers,
         control, stride, shot):
    endpoint = directory / f"linux-{level}"
    trace, serial = endpoint.with_suffix(".trace"), endpoint.with_suffix(".serial")
    guards = (BASE - 4, BASE + stride * HEIGHT)
    args = machine_args(emulator, firmware, lk, virt, entry, level, len(prefix),
                        endpoint, trace, guards, f"file:{serial}", payload)
    regions = expected_map(lk, KERNEL_ADDRESS, DTB_ADDRESS)
    blocked = sum(b - a for a, b, exclude in regions if exclude)
    logs = sum(b - a for a, b, _ in buffers)
    ranges = None
    if control:
        if any((a, b, True) not in regions for a, b, _ in buffers):
            raise ValueError("Unexpected or overlapping Samsung log reservations")
        ranges = combine([item for item in regions if not item[2]] + buffers)
    with subprocess.Popen(args) as qemu:
        try:
            deadline = time.monotonic() + TIMEOUT
            with monitor(qemu, endpoint, deadline) as (command, read_word):
                observe(qemu, trace, serial, deadline, control)
                command("stop")
                verify_handoff(command, read_word, endpoint, lk, level, "linux")
                if any(read_word(address) != CANARY for address in guards):
                    raise RuntimeError("Linux or EFI wrote outside the GOP surface")
                if control:
                    capture(command, endpoint, stride, shot)
        finally:
            qemu.terminate()
    pcs = verify_trace(trace, LINUX)
    if any(not any(a <= pc < b and not reserved for a, b, reserved in regions)
           for pc in pcs.values()):
        raise ValueError("DXE or BDS outside mapped RAM")
    result = check_output(serial.read_bytes(), level, read_inventory(lk), blocked, logs,
                          ranges=ranges, stride=stride)
    stage = "Linux PID 1 and 256 MiB test" if control else "Android first-stage init and four modules"
    print(f"QEMU {CPU} EL{level}, EFI to {stage} verified. "
          f"EFI free {result['efi_free_pages'] / 256:.3f} MiB, "
          f"Linux {result['linux_available_kib']}K/{result['linux_total_kib']}K available. "
          f"Later state: {result['later_state']}.")
    return result


def run(directory, firmware, emulator, source, board, negative, control, shot, padded,
        ram_shape="mblocks"):
    data = firmware.read_bytes()
    if inspect_fd(data).profile != "qemu-linux":
        raise ValueError("Expected qemu-linux lab firmware")
    preamble = check_board_model(directory, emulator)
    if control:
        payload, vendor = prepare_debian(directory, source), None
    else:
        payload, vendor = prepare_stock(directory, source)
    if board is None:
        board = directory / "base.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", board,
                        FIXTURES / "a05m-base.dts"], check=True)
    lk, entry = directory / "lk.dtb", directory / "entry.bin"
    make_fixture(board, lk, ram_shape)
    put(lk, "/serial@11002000", "status", "disabled", kind="s")
    stride = make_console(lk, 'padded' if padded else 'native')
    put(lk, HARNESS, "a05,linux-test")
    virt, buffers = model_tree(directory, vendor, lk)
    results = []
    for level, prefix in ((1, preamble), (2, b"")):
        write_entry(entry, prefix=prefix)
        results.append(boot(directory, firmware, emulator, payload, lk, virt, entry, level,
                            prefix, buffers, control, stride, shot if level == 2 else None))
        for case in negative:
            alt, machine = directory / "bad-lk.dtb", directory / "bad-virt.dtb"
            shutil.copyfile(lk, alt)
            shutil.copyfile(virt, machine)
            bad_input(alt, machine, case)
            run_case(directory, firmware, alt, machine, entry, case, level, services=True, reject=True,
                     emulator=emulator, prefix_size=len(prefix), expanded=True, kernel_pair=payload)
    return {"profile": "qemu-linux", "firmware_sha256": hashlib.sha256(data).hexdigest(),
            "machine": "virt, A05 GICv3, 4096 MiB", "tests": results,
            "rejected_per_level": list(negative), "hardware_test": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("source", type=Path, help="Stock boot image directory or --debian kernel file")
    parser.add_argument("--debian", action="store_true", help="Run the Debian kernel and project PID 1")
    parser.add_argument("--capture", type=Path, help="Save the Debian EL2 framebuffer as a PNG")
    parser.add_argument("--padded", action="store_true", help="Test a 736-pixel stride")
    parser.add_argument("dtb", type=Path, nargs="?", help="Optional combined factory DTB")
    parser.add_argument("--a05-emulator", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Save only the checked measurements to a new JSON file")
    parser.add_argument("--boot-only", action="store_true", help="Omit rejection cases")
    args = parser.parse_args()
    if args.capture and (not args.debian or args.capture.exists()):
        parser.error("--capture needs --debian and a new PNG path")
    with tempfile.TemporaryDirectory() as temporary:
        report = run(Path(temporary), args.firmware.resolve(strict=True),
                     args.a05_emulator.resolve(strict=True), args.source, args.dtb,
                     () if args.boot_only else REJECTED, args.debian, args.capture, args.padded,
                     args.ram_shape)
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
