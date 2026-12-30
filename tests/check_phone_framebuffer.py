"""Check the DXE marker writes against a synthetic loader framebuffer in QEMU."""

import argparse
import json
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time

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
REJECT_CASES = ("wrong-board", "no-low-bank", "reserved-pool", "bad-magic", "oversize-dtb",
                "gic-in-pool", "overlap-banks", "wrapping-bank", "unaligned-bank")
PAINT_CASES = ("native", "split", "padded-dtb", "relocate-pool")
DONE = re.compile(rb"^(0x[0-9a-f]+):\s+d2940bdf\b[^\n]*\n0x[0-9a-f]+:\s+f2ba1c5f\b", re.I | re.M)
REJECT = re.compile(rb"^0x[0-9a-f]+:\s+d2940a3f\b[^\n]*\n0x[0-9a-f]+:\s+f2bbc03f\b", re.I | re.M)


def make_fixture(source, output):
    """Apply the loader's observed memory map to a full or standalone test tree."""
    overlay = output.with_suffix(".dtbo")
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", overlay,
                    FIXTURES / "a05m-lk.dtso"], check=True)
    subprocess.run(["fdtoverlay", "-i", source, "-o", output, overlay], check=True)


def write_entry(path):
    # QEMU-only harness, separate from the FD. Observe CurrentEL before the
    # handoff, then set x0..x3 as LK would for an AArch64 Linux Image.
    code = [
        0x10000005,  # adr x5, .
        0xd5384244,  # mrs x4, CurrentEL
        0xb90040a4,  # str w4, [x5, #0x40]
        0xaa1f03e4,  # mov x4, xzr
        0xaa1f03e5,  # mov x5, xzr
        0xd2a00000 | ((DTB_ADDRESS >> 16) << 5),
        0xaa1f03e1,  # mov x1, xzr
        0xaa1f03e2,  # mov x2, xzr
        0xaa1f03e3,  # mov x3, xzr
    ]
    displacement = KERNEL_ADDRESS - TEST_ENTRY_ADDRESS - 4 * len(code)
    if DTB_ADDRESS & 0xffff or displacement % 4 or not -(1 << 27) <= displacement < 1 << 27:
        raise ValueError("Unencodable A05 test addresses")
    code.append(0x14000000 | ((displacement // 4) & 0x03ffffff))
    path.write_bytes(struct.pack(f"<{len(code)}I", *code))


def check_pixels(qemu, endpoint, level, trace, case, fixture):
    deadline = time.monotonic() + TIMEOUT
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        while True:
            try:
                client.connect(str(endpoint))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if qemu.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("QEMU did not open its monitor") from None
                time.sleep(0.05)
        client.settimeout(2)
        with client.makefile("rwb") as stream:
            json.loads(stream.readline())

            def command(name, args=None):
                request = {"execute": name}
                if args is not None:
                    request["arguments"] = args
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                while True:
                    result = json.loads(stream.readline())
                    if "return" in result:
                        return result["return"]
                    if "error" in result:
                        raise RuntimeError(result["error"])

            def read_word(address):
                info = command("human-monitor-command", {"command-line": f"xp /1wx {address:#x}"})
                word = re.search(r":\s*(0x[0-9a-f]+)", info, re.I)
                if word is None:
                    raise RuntimeError(f"QEMU could not read framebuffer memory: {info}")
                return int(word[1], 16)

            command("qmp_capabilities")
            # An unexplained stop must never make a negative test pass.
            while True:
                if trace.exists():
                    if trace.stat().st_size > 32 * 1024 * 1024:
                        raise RuntimeError("Excessive trace before the diagnostic marker")
                    log = trace.read_bytes()
                    if b"Taking exception" in log:
                        raise RuntimeError("Unexpected CPU exception during the phone diagnostic")
                    done = DONE.search(log)
                    reject = REJECT.search(log)
                    if done or reject:
                        break
                if qemu.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"{case}: missing both DXE and SEC rejection markers")
                time.sleep(0.05)
            command("stop")
            if b"Taking exception" in trace.read_bytes():
                raise RuntimeError("Unexpected CPU exception during the phone diagnostic")
            if bool(reject) != (case in REJECT_CASES) or bool(reject) == bool(done):
                raise RuntimeError(f"{case}: unexpected SEC/DXE result")
            if done:
                pc = int(done[1], 16)
                pool_end = 0x6d000000 if case == "relocate-pool" else 0x6e000000
                if not pool_end - 0x4000000 <= pc < pool_end:
                    raise RuntimeError(f"DXE at {pc:#x} is outside the selected low RAM pool")
            observed = read_word(TEST_ENTRY_ADDRESS + 0x40)
            if observed != level << 2:
                raise RuntimeError(f"Expected EL{level}, got CurrentEL={observed:#x}")
            tree = fixture.read_bytes()
            dump = endpoint.with_suffix(".tree")
            command("pmemsave", {"val": DTB_ADDRESS, "size": len(tree), "filename": str(dump)})
            if dump.read_bytes() != tree:
                raise RuntimeError(f"{case}: firmware changed LK's DTB")
            dump = endpoint.with_suffix(".pixels")
            command("pmemsave", {"val": BASE - 4, "size": END + 8, "filename": str(dump)})
            guard = struct.pack("<I", CANARY)
            expected = guard + (b"\xff" * 65536 + bytes(65536)) * 8 + guard
            if case not in PAINT_CASES:
                expected = guard + bytes(END - 4) + guard + guard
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

    if case == "native":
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


def run_case(directory, firmware, fixture, machine_dtb, entry, case, level):
    endpoint = directory / f"qmp-{case}-{level}"
    trace = endpoint.with_suffix(".log")
    virtualization = "on" if level == 2 else "off"
    with subprocess.Popen([
        "qemu-system-aarch64", "-machine", f"virt,gic-version=3,virtualization={virtualization}",
        "-cpu", CPU, "-m", "4096", "-display", "none", "-serial", "none",
        "-dtb", str(machine_dtb), "-d", "in_asm,int", "-D", str(trace),
        "-monitor", "none", "-qmp", f"unix:{endpoint},server=on,wait=off",
        "-device", f"loader,file={firmware},addr={KERNEL_ADDRESS:#x},force-raw=on",
        "-device", f"loader,file={fixture},addr={DTB_ADDRESS:#x},force-raw=on",
        "-device", f"loader,file={entry},addr={TEST_ENTRY_ADDRESS:#x},force-raw=on,cpu-num=0",
        "-device", f"loader,addr={BASE - 4:#x},data={CANARY:#x},data-len=4",
        "-device", f"loader,addr={BASE + END - 4:#x},data={CANARY:#x},data-len=4",
        "-device", f"loader,addr={BASE + END:#x},data={CANARY:#x},data-len=4",
    ]) as qemu:
        try:
            check_pixels(qemu, endpoint, level, trace, case, fixture)
        finally:
            qemu.terminate()
    trace.unlink()
    stage = "SEC rejected input" if case in REJECT_CASES else "DXE complete"
    result = "full pattern" if case in PAINT_CASES else "untouched framebuffer"
    print(f"QEMU {CPU} EL{level} {case}: {stage}, {result}, DTB and both guards verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?", help="Optional factory DTB with overlay 0 applied")
    parser.add_argument("--disable-uart", action="store_true",
                        help="Mark UART0 disabled in the test device tree.")
    parser.add_argument("--matrix", action="store_true", help="Exercise split and unsafe inputs too.")
    args = parser.parse_args()
    firmware = args.firmware.resolve(strict=True)
    cases = ["native"]
    if args.matrix:
        cases.extend([*SPLIT_CASES, *TAG_CASES,
                      "no-reservation", "no-map-missing", "disabled", "reusable",
                      "other-owner", "initrd-overlap", "wrong-reservation",
                      "padded-dtb", "relocate-pool", *REJECT_CASES])
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        entry = directory / "qemu-entry.bin"
        write_entry(entry)
        # virt otherwise reserves a 1 MiB generated DTB at 0x40000000,
        # overlapping the FD. Keep QEMU's unused copy separate from x0.
        machine_dtb = directory / "machine.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine_dtb,
                        FIXTURES / "a05m-base.dts"], check=True)
        template = directory / "template.dtb"
        make_fixture(args.dtb or machine_dtb, template)
        if args.disable_uart:
            subprocess.run(["fdtput", "-t", "s", template, "/serial@11002000",
                            "status", "disabled"], check=True)
        fixture = directory / "framebuffer.dtb"
        for case in cases:
            shutil.copyfile(template, fixture)
            configure_case(fixture, case)
            for level in (1, 2):
                run_case(directory, firmware, fixture, machine_dtb, entry, case, level)


if __name__ == "__main__":
    main()
