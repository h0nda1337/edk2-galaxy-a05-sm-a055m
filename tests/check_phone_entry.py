"""Test the minimal FD's direct arm64 entry on virtual A55 CPUs, without a phone."""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

from check_phone_framebuffer import (BASE, DTB_ADDRESS, END, FIXTURES, KERNEL_ADDRESS,
                                     TEST_ENTRY_ADDRESS, TIMEOUT, expected_pixels, machine_args,
                                     make_fixture)
from qemu_monitor import monitor
from qemu_signals import DIAGNOSTIC, REJECT, verify_trace, wait_for_marker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inspect_fd import FV_OFFSET, inspect_fd
from package_boot_tar import read_boot_only
from package_boot_v4 import unpack_candidate

ICACHE = 1 << 12
DCACHE = 1 << 2
MMU = 1
CONTROL = {"icache": ICACHE, "icache-align": ICACHE | 2, "dcache": DCACHE, "mmu": MMU,
           "mmu-caches": ICACHE | DCACHE | MMU}
PASS = ("normal", "icache", "icache-align", "eight-byte-tree", "relocated", "adjacent-tree")
REJECTED = ("dcache", "mmu", "mmu-caches", "null-tree", "unaligned-tree", "unaligned-fd",
            "inside-fd", "bad-size", "bad-magic", "short-tree")


def make_entry(directory):
    obj = directory / "entry.o"
    binary = directory / "entry.bin"
    subprocess.run(["aarch64-linux-gnu-as", FIXTURES / "entry-state.S", "-o", obj], check=True)
    subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", "-j", ".text", obj, binary], check=True)
    data = binary.read_bytes()
    if len(data) != 8192 or any(data[0x40:0xa8]):
        raise ValueError("Unexpected caller size or non-empty handoff field")
    return data


def prepare(case, image, tree, code):
    firmware, fixture, entry = bytearray(image), bytearray(tree), bytearray(code)
    address, location = KERNEL_ADDRESS, DTB_ADDRESS
    if case == "relocated":
        address += 16 << 20
    elif case == "eight-byte-tree":
        location += 8
    elif case == "adjacent-tree":
        location = address + len(image)
    elif case == "unaligned-tree":
        location += 4
    elif case == "unaligned-fd":
        address += 4
    elif case == "short-tree":
        struct.pack_into(">I", fixture, 4, 39)
    elif case == "inside-fd":
        if 4096 + len(tree) > FV_OFFSET:
            raise ValueError("Cannot fit the overlap test in the FD's scratch space")
        firmware[4096:4096 + len(tree)] = tree
    elif case in ("bad-size", "bad-magic"):
        firmware[16 if case == "bad-size" else 56] ^= 1
    x0 = {"null-tree": 0, "inside-fd": address + 4096}.get(case, location)
    struct.pack_into("<3Q", entry, 0x40, address, x0, CONTROL.get(case, 0))
    return firmware, fixture, entry, address, location, x0


def observe(qemu, endpoint, trace, level, case, inputs):
    firmware, tree, _, address, location, x0 = inputs
    accepted = case in PASS
    expected = DIAGNOSTIC if accepted else (REJECT,)
    deadline = time.monotonic() + TIMEOUT
    with monitor(qemu, endpoint, deadline) as (command, _):
        def read(start, size):
            dump = endpoint.with_suffix(".dump")
            command("pmemsave", {"val": start, "size": size, "filename": str(dump)})
            return dump.read_bytes()

        wait_for_marker(qemu, trace, expected, deadline)
        command("stop")
        el, sctlr, target, tree_arg, daif = struct.unpack("<5Q", read(TEST_ENTRY_ADDRESS + 0x80, 40))
        if (el, sctlr & 0x1007, target, tree_arg, daif & 0x3c0) != (
                level << 2, CONTROL.get(case, 0), address, x0, 0x3c0):
            raise ValueError("Emulated CPU state did not match the requested handoff")
        verify_trace(trace, expected, 0x6e000000)
        if read(location, len(tree)) != tree:
            raise ValueError("Unexpected DTB modification")
        pixels = expected_pixels("native" if accepted else "rejected")
        if read(BASE - 4, END + 8) != pixels:
            raise ValueError("Wrong early pattern or framebuffer guard")
        if not accepted and read(address, len(firmware)) != firmware:
            raise ValueError("Early rejection changed the loaded Image")


def run(directory, image, board, cases):
    machine = directory / "base.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                    FIXTURES / "a05m-base.dts"], check=True)
    template = directory / "template.dtb"
    make_fixture(board or machine, template)
    tree = template.read_bytes()
    code = make_entry(directory)
    fd = directory / "test.fd"
    dtb = directory / "test.dtb"
    entry = directory / "caller.bin"
    for case in cases:
        params = prepare(case, image, tree, code)
        for path, data in zip((fd, dtb, entry), params[:3], strict=True):
            path.write_bytes(data)
        for level in (1, 2):
            endpoint = directory / f"entry-{case}-{level}"
            trace = endpoint.with_suffix(".log")
            args = machine_args("qemu-system-aarch64", fd, dtb, machine, entry, level, 0, endpoint,
                                trace, (BASE - 4, BASE + END - 4, BASE + END),
                                image_address=params[3], tree_address=params[4])
            print(f"EL{level} {case}", end=" ", flush=True)
            with subprocess.Popen(args) as qemu:
                try:
                    observe(qemu, endpoint, trace, level, case, params)
                    print("DXE verified" if case in PASS else "early rejection verified", flush=True)
                finally:
                    qemu.terminate()
            trace.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--case", choices=PASS + REJECTED)
    parser.add_argument("--from-boot-tar", action="store_true",
                        help="Use a local minimal boot-only TAR instead of a raw FD")
    args = parser.parse_args()
    image = args.firmware.read_bytes()
    if args.from_boot_tar:
        print("Archive SHA-256", hashlib.sha256(image).hexdigest(), flush=True)
        image = unpack_candidate(read_boot_only(image))
    report = inspect_fd(image)
    if report.profile != "minimal":
        parser.error("Expected the minimal diagnostic without UART")
    print("FD SHA-256", report.sha256, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), image, args.dtb, (args.case,) if args.case else PASS + REJECTED)


if __name__ == "__main__":
    main()
