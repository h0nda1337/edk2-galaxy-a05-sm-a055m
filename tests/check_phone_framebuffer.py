"""Check ARM64 entry, the original LK tree and each diagnostic stripe in QEMU."""

import argparse
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time

import expanded_memory
from memory_report import verify_memory
from qemu_monitor import monitor
from qemu_signals import (DIAGNOSTIC, MMU_WORDS, REJECT, SEC_WORDS, SERVICES,
                          verify_trace, wait_for_marker)

BASE = 0x75e50000
SIZE = 0xfb0000
RESERVATION = "/reserved-memory/mblock-16-framebuffer"
END = 0x100000
CANARY = 0x13579bdf
TIMEOUT = 15
KERNEL_ADDRESS = 0x40080000
DTB_ADDRESS = 0x4bc80000
TEST_ENTRY_ADDRESS = 0x40800000
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CPU = "cortex-a55"
SPLIT_CASES = ("split", "uninitialized", "missing-panel-flag")
TAG_CASES = ("bad-tag", "short-tag", "oversize-tag", "wrong-endian",
             "bad-base", "high-base", "panel-absent", "bad-size")
UART_REJECT_CASES = ("uart-disabled", "uart-missing", "uart-shifted", "uart-short")
REJECT_CASES = ("wrong-board", "no-low-bank", "reserved-pool", "bad-magic", "oversize-dtb",
                "gic-in-pool", "overlap-banks", "wrapping-bank", "unaligned-bank")
PAINT_CASES = ("native", "split", "padded-dtb", "relocate-pool", "hold-sec", "hold-mmu",
               "trim-high-bank", "omit-high-bank", *expanded_memory.PASS)


def hold_location(firmware, case):
    """Return the guest address immediately after an early marker."""
    if case not in ("hold-sec", "hold-mmu"):
        return None
    words = SEC_WORDS if case == "hold-sec" else MMU_WORDS
    marker = struct.pack("<II", *words)
    image = firmware.read_bytes()
    if image.count(marker) != 1 or image.index(marker) % 4:
        raise ValueError(f"{case}: missing or ambiguous SEC marker")
    return KERNEL_ADDRESS + image.index(marker) + len(marker)


def expected_pixels(case, services=False):
    stages = 4 if services else 3
    stages = {"hold-sec": 1, "hold-mmu": 2}.get(case, stages if case in PAINT_CASES else 0)
    # The last word of the unused application region doubles as an inner guard.
    data = bytearray(END)
    struct.pack_into("<I", data, END - 4, CANARY)
    for stage in range(stages):
        cycles = 1 << stage
        width = 0x20000 // cycles
        stripe = b"\xff" * width + b"\0\0\0\xff" * (width // 4)
        data[stage * 0x40000:(stage + 1) * 0x40000] = stripe * cycles
    guard = struct.pack("<I", CANARY)
    return guard + data + guard


def make_fixture(source, output, ram_shape="mblocks"):
    """Apply the loader's observed memory map to a full or standalone test tree."""
    overlay = output.with_suffix(".dtbo")
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", overlay,
                    FIXTURES / "a05m-lk.dtso"], check=True)
    subprocess.run(["fdtoverlay", "-i", source, "-o", output, overlay], check=True)
    expanded_memory.select_shape(output, ram_shape, KERNEL_ADDRESS, DTB_ADDRESS)


def write_entry(path, hold=None, prefix=b""):
    # QEMU-only harness, separate from the FD. Observe CurrentEL before the
    # handoff, then set x0..x3 as LK would for an AArch64 Linux Image.
    code = [
        0x10000005,  # adr x5, .
        0xd5384244,  # mrs x4, CurrentEL
        0xb90080a4,  # str w4, [x5, #0x80]
        0xaa1f03e4,  # mov x4, xzr
        0xaa1f03e5,  # mov x5, xzr
        0xd2a00000 | ((DTB_ADDRESS >> 16) << 5),
        0xaa1f03e1,  # mov x1, xzr
        0xaa1f03e2,  # mov x2, xzr
        0xaa1f03e3,  # mov x3, xzr
    ]
    if hold is not None:
        # Only the QEMU harness simulates a stall. Store 'b .' in guest RAM
        # after reset has loaded the original FD and before the first fetch.
        if not KERNEL_ADDRESS < hold < KERNEL_ADDRESS + 0x300000 or hold % 4:
            raise ValueError("Unexpected diagnostic marker address")
        code.extend([
            0xd2800006 | ((hold & 0xffff) << 5),  # movz x6, low
            0xf2a00006 | ((hold >> 16) << 5),     # movk x6, high, lsl #16
            0x52a28007,  # movz w7, #0x1400, lsl #16
            0xb90000c7,  # str w7, [x6]
            0xd5033f9f,  # dsb sy
            0xd5033fdf,  # isb
            0xaa1f03e6,  # mov x6, xzr
            0xaa1f03e7,  # mov x7, xzr
        ])
    displacement = KERNEL_ADDRESS - TEST_ENTRY_ADDRESS - 4 * len(code)
    if DTB_ADDRESS & 0xffff or displacement % 4 or not -(1 << 27) <= displacement < 1 << 27:
        raise ValueError("Unencodable A05 test addresses")
    code.append(0x14000000 | ((displacement // 4) & 0x03ffffff))
    path.write_bytes(prefix + struct.pack(f"<{len(code)}I", *code))


def verify_handoff(command, read_word, endpoint, fixture, level, case):
    observed = read_word(TEST_ENTRY_ADDRESS + 0x80)
    if observed != level << 2:
        raise RuntimeError(f"Expected EL{level}, got CurrentEL={observed:#x}")
    tree = fixture.read_bytes()
    dump = endpoint.with_suffix(".tree")
    command("pmemsave", {"val": DTB_ADDRESS, "size": len(tree), "filename": str(dump)})
    if dump.read_bytes() != tree:
        raise RuntimeError(f"{case}: firmware changed LK's DTB")


def machine_args(emulator, firmware, fixture, machine_dtb, entry, level, prefix_size,
                 endpoint, trace, guards, serial="none", kernel_pair=None, ram_sources=None,
                 image_address=KERNEL_ADDRESS, tree_address=DTB_ADDRESS):
    if prefix_size and (level != 1 or not 0 < prefix_size <= 4096 or prefix_size % 4):
        raise ValueError("Invalid QEMU EL1 entry prefix")
    start = TEST_ENTRY_ADDRESS - prefix_size
    virtualization = "on" if level == 2 or prefix_size else "off"
    machine = f"virt,gic-version=3,virtualization={virtualization}"
    payload = []
    if ram_sources is not None:
        if kernel_pair:
            raise ValueError("Use only one Linux payload transport")
        machine += ",acpi=off"
        payload = ["-no-reboot", "-no-shutdown"]
        for address, source in ram_sources:
            payload.extend(["-device", f"loader,file={source},addr={address:#x},force-raw=on"])
    elif kernel_pair:
        # Advertise files over fw_cfg. The reset PC still belongs to the LK
        # fixture. Keep virt's devices consistent with the dumped FDT.
        image, initrd = kernel_pair
        machine += ",acpi=off"
        payload = ["-bios", firmware, "-kernel", image, "-initrd", initrd, "-no-reboot", "-no-shutdown"]
    debug = []
    if trace is not None:
        debug.extend(["-d", "in_asm,int,guest_errors", "-D", str(trace)])
    if endpoint is not None:
        debug.extend(["-qmp", f"unix:{endpoint},server=on,wait=off"])
    sentinels = []
    for address in guards:
        sentinels.extend(["-device", f"loader,addr={address:#x},data={CANARY:#x},data-len=4"])
    return [
        emulator, "-machine", machine, *payload,
        "-nic", "none",
        "-cpu", CPU, "-m", "4096", "-display", "none", "-serial", serial,
        "-dtb", str(machine_dtb), "-monitor", "none", *debug,
        "-device", f"loader,file={firmware},addr={image_address:#x},force-raw=on",
        "-device", f"loader,file={fixture},addr={tree_address:#x},force-raw=on",
        "-device", f"loader,file={entry},addr={start:#x},force-raw=on,cpu-num=0",
        *sentinels,
    ]


def check_pixels(qemu, endpoint, level, trace, case, fixture, services, reject, expanded):
    deadline = time.monotonic() + TIMEOUT
    with monitor(qemu, endpoint, deadline) as (command, read_word):
        expected = SERVICES if services else DIAGNOSTIC
        if reject:
            expected = (REJECT,)
        else:
            expected = expected[:{"hold-sec": 1, "hold-mmu": 2}.get(case, len(expected))]
        wait_for_marker(qemu, trace, expected, deadline)
        command("stop")
        pool_end = 0x6d000000 if case == "relocate-pool" else 0x6e000000
        pcs = verify_trace(trace, expected, None if expanded else pool_end)
        if expected == SERVICES:
            regions = expanded_memory.expected_map(fixture, KERNEL_ADDRESS, DTB_ADDRESS) if expanded else None
            verify_memory(command, endpoint, fixture, pool_end, regions, pcs.values())
            for address in expanded_memory.GUARDS.get(case, ()):
                if read_word(address) != CANARY:
                    raise RuntimeError(f"Changed reserved page guard at {address:#x}")
        verify_handoff(command, read_word, endpoint, fixture, level, case)
        dump = endpoint.with_suffix(".pixels")
        command("pmemsave", {"val": BASE - 4, "size": END + 8, "filename": str(dump)})
        expected = expected_pixels(case, services)
        actual = dump.read_bytes()
        if actual != expected:
            mismatch = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                            min(len(actual), len(expected)))
            raise RuntimeError(f"Unexpected byte or guard at {BASE - 4 + mismatch:#x}")


def configure_case(path, case):
    def put(node, prop, *values, kind="x"):
        subprocess.run(["fdtput", "-t", kind, path, node, prop, *values], check=True)

    def delete(node, prop):
        subprocess.run(["fdtput", "-d", path, node, prop], check=True)

    if case in ("native", "hold-sec", "hold-mmu"):
        return
    if case in ("padded-dtb", "bad-magic", "oversize-dtb"):
        tree = bytearray(path.read_bytes())
        if case == "padded-dtb":
            tree.extend(b"\xa5" * (0x80000 - len(tree)))
            struct.pack_into(">I", tree, 4, len(tree))
        elif case == "bad-magic":
            tree[0] ^= 1
        else:
            struct.pack_into(">I", tree, 4, 0x200001)
        path.write_bytes(tree)
        return
    if case in SPLIT_CASES + TAG_CASES:
        # A bad native tag must win over otherwise valid split fields.
        put("/chosen", "atag,videolfb-fb_base_l", f"{BASE:x}")
        put("/chosen", "atag,videolfb-vramSize", f"{SIZE:x}")
        put("/chosen", "atag,videolfb-islcm_inited", "0" if case == "uninitialized" else "1")
        if case in SPLIT_CASES:
            delete("/chosen", "atag,videolfb")
            if case == "missing-panel-flag":
                delete("/chosen", "atag,videolfb-islcmfound")
        else:
            base = BASE + {"bad-base": 4096, "high-base": 1 << 32}.get(case, 0)
            endian = ">" if case == "wrong-endian" else "<"
            tag = struct.pack(endian + "QIII40s", base,
                              int(case != "panel-absent"), 6015,
                              SIZE - (4096 if case == "bad-size" else 0), b"synthetic")
            if case == "bad-tag":
                tag = tag[:16]
            elif case == "short-tag":
                tag = tag[:59]
            elif case == "oversize-tag":
                tag += bytes(4)
            put("/chosen", "atag,videolfb", *tag.hex(" ").split(), kind="bx")
    elif case in UART_REJECT_CASES:
        uart = "/serial@11002000"
        if case == "uart-disabled":
            put(uart, "status", "disabled", kind="s")
        elif case == "uart-missing":
            subprocess.run(["fdtput", "-r", path, uart], check=True)
        else:
            put(uart, "reg", "0", "11002004" if case == "uart-shifted" else "11002000", "0", "ffc")
    elif case == "no-reservation":
        subprocess.run(["fdtput", "-r", path, RESERVATION], check=True)
    elif case == "no-map-missing":
        delete(RESERVATION, "no-map")
    elif case == "disabled":
        put(RESERVATION, "status", "disabled", kind="s")
    elif case == "reusable":
        put(RESERVATION, "reusable")
    elif case in ("other-owner", "relocate-pool", "reserved-pool"):
        node = "/reserved-memory/extra"
        subprocess.run(["fdtput", "-c", path, node], check=True)
        start, size = {
            "other-owner": (BASE + 0x1000, 0x1000),
            "relocate-pool": (0x6d000000, 0x01000000),
            "reserved-pool": (0x4e000000, 0x20000000),
        }[case]
        put(node, "reg", "0", f"{start:x}", "0", f"{size:x}")
    elif case == "no-low-bank":
        put("/memory", "reg", "0", "40000000", "0", "bc80000", "1", "0", "0", "3ffff000")
    elif case in ("trim-high-bank", "omit-high-bank"):
        cells = subprocess.check_output(["fdtget", "-t", "x", path, "/memory", "reg"], text=True).split()
        if cells in (expanded_memory.SHAPES["ranks"], expanded_memory.SHAPES["contiguous"]):
            end = 0x120000000 if case == "trim-high-bank" else 0x100000000
            cells[-2:] = ["0", f"{end - int(cells[-3], 16):x}"]
        elif cells[-4:] == ["0", "ffc00000", "0", "403ff000"]:
            if case == "trim-high-bank":
                cells[-1] = "203ff000"
            else:
                del cells[-4:]
        else:
            raise ValueError("Unexpected high bank in the A05 test handoff")
        put("/memory", "reg", *cells)
    elif case == "gic-in-pool":
        put("/interrupt-controller", "reg", "0", "6a000000", "0", "40000",
            "0", "c040000", "0", "200000")
    elif case in ("overlap-banks", "wrapping-bank", "unaligned-bank"):
        extra = {
            "overlap-banks": ("0", "50000000", "0", "1000"),
            "wrapping-bank": ("ffffffff", "fffff000", "0", "2000"),
            "unaligned-bank": ("1", "1", "0", "1000"),
        }[case]
        put("/memory", "reg", "0", "4e000000", "0", "20000000", *extra)
    elif case == "wrong-board":
        put("/", "compatible", "synthetic,unsupported", kind="s")
    elif case == "initrd-overlap":
        put("/chosen", "linux,initrd-start", f"{BASE:x}")
        put("/chosen", "linux,initrd-end", f"{BASE + 0x1000:x}")
    elif case == "wrong-reservation":
        put(RESERVATION, "reg", "0", f"{BASE:x}", "0", f"{SIZE - 4096:x}")
    else:
        raise ValueError(case)


def run_case(directory, firmware, fixture, machine_dtb, entry, case, level, *,
             services=False, reject=False, emulator="qemu-system-aarch64", prefix_size=0,
             expanded=False, kernel_pair=None, ram_sources=None):
    reject = reject or case in REJECT_CASES + UART_REJECT_CASES
    endpoint = directory / f"qmp-{case}-{level}"
    trace = endpoint.with_suffix(".log")
    guards = (BASE - 4, BASE + END - 4, BASE + END, *expanded_memory.GUARDS.get(case, ()))
    args = machine_args(emulator, firmware, fixture, machine_dtb, entry, level, prefix_size,
                        endpoint, trace, guards, kernel_pair=kernel_pair, ram_sources=ram_sources)
    with subprocess.Popen(args) as qemu:
        try:
            check_pixels(qemu, endpoint, level, trace, case, fixture, services, reject, expanded)
        finally:
            qemu.terminate()
    trace.unlink()
    stage = "EFI app returned success" if services else "DXE complete"
    if reject:
        stage = "SEC rejected input"
    if case.startswith("hold-"):
        stage = "simulated stop"
    result = "stage pattern" if case in PAINT_CASES else "untouched framebuffer"
    print(f"QEMU {CPU} EL{level} {case}: {stage}, {result}, DTB and both guards verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    expanded_memory.add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?", help="Optional factory DTB with overlay 0 applied")
    parser.add_argument("--disable-uart", action="store_true",
                        help="Mark UART0 disabled in the test device tree.")
    parser.add_argument("--matrix", action="store_true", help="Exercise split and unsafe inputs too.")
    parser.add_argument("--uart-negative", action="store_true",
                        help="Only malformed UART inputs for the separate --phone-uart build")
    args = parser.parse_args()
    if args.uart_negative and (args.matrix or args.disable_uart):
        parser.error("--uart-negative runs separately")
    firmware = args.firmware.resolve(strict=True)
    cases = list(UART_REJECT_CASES) if args.uart_negative else ["native"]
    if args.matrix:
        cases.extend([*SPLIT_CASES, *TAG_CASES,
                      "no-reservation", "no-map-missing", "disabled", "reusable",
                      "other-owner", "initrd-overlap", "wrong-reservation",
                      "padded-dtb", "relocate-pool", "hold-sec", "hold-mmu", *REJECT_CASES])
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        entry = directory / "qemu-entry.bin"
        # virt otherwise reserves a 1 MiB generated DTB at 0x40000000,
        # overlapping the FD. Keep QEMU's unused copy separate from x0.
        machine_dtb = directory / "machine.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine_dtb,
                        FIXTURES / "a05m-base.dts"], check=True)
        template = directory / "template.dtb"
        make_fixture(args.dtb or machine_dtb, template, args.ram_shape)
        if args.disable_uart:
            subprocess.run(["fdtput", "-t", "s", template, "/serial@11002000",
                            "status", "disabled"], check=True)
        fixture = directory / "framebuffer.dtb"
        for case in cases:
            write_entry(entry, hold_location(firmware, case))
            shutil.copyfile(template, fixture)
            configure_case(fixture, case)
            for level in (1, 2):
                run_case(directory, firmware, fixture, machine_dtb, entry, case, level)


if __name__ == "__main__":
    main()
