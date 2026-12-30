"""Check the DXE marker writes against a synthetic loader framebuffer in QEMU."""

import argparse
import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time

BASE = 0x75e50000
SIZE = 0xfb0000
END = 0x100000
CANARY = 0x13579bdf
TIMEOUT = 15
KERNEL_ADDRESS = 0x40080000
DTB_ADDRESS = 0x4bc80000
TEST_ENTRY_ADDRESS = 0x40800000
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CPU = "cortex-a55"


def make_fixture(source, output):
    """Apply the loader's observed memory map to a full or standalone test tree."""
    overlay = output.with_suffix(".dtbo")
    if source is None:
        source = output.with_suffix(".base.dtb")
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", source,
                        FIXTURES / "a05m-base.dts"], check=True)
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


def check_pixels(qemu, endpoint, level):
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
            while read_word(BASE + 0xe0000) != 0xffffffff or read_word(BASE + END - 4) != 0:
                if time.monotonic() >= deadline:
                    raise RuntimeError("The DXE marker did not reach the last band")
                time.sleep(0.10)
            command("stop")
            observed = read_word(TEST_ENTRY_ADDRESS + 0x40)
            if observed != level << 2:
                raise RuntimeError(f"Expected EL{level}, got CurrentEL={observed:#x}")
            dump = endpoint.with_suffix(".pixels")
            command("pmemsave", {"val": BASE - 4, "size": END + 8, "filename": str(dump)})
            guard = struct.pack("<I", CANARY)
            expected = guard + (b"\xff" * 65536 + bytes(65536)) * 8 + guard
            actual = dump.read_bytes()
            if actual != expected:
                mismatch = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                                min(len(actual), len(expected)))
                raise RuntimeError(f"Unexpected byte or guard at {BASE - 4 + mismatch:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?", help="Optional factory DTB with overlay 0 applied")
    parser.add_argument("--disable-uart", action="store_true",
                        help="Mark UART0 disabled in the test device tree.")
    args = parser.parse_args()
    firmware = args.firmware.resolve(strict=True)
    with tempfile.TemporaryDirectory() as directory:
        fixture = Path(directory) / "framebuffer.dtb"
        make_fixture(args.dtb, fixture)
        if args.disable_uart:
            subprocess.run(["fdtput", "-t", "s", fixture, "/serial@11002000",
                            "status", "disabled"], check=True)
        entry = Path(directory) / "qemu-entry.bin"
        write_entry(entry)
        # virt otherwise reserves a 1 MiB generated DTB at 0x40000000,
        # overlapping the FD. Keep QEMU's unused copy separate from x0.
        machine_dtb = Path(directory) / "machine.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine_dtb,
                        FIXTURES / "a05m-base.dts"], check=True)
        for level, virtualization in ((1, "off"), (2, "on")):
            endpoint = Path(directory) / f"qmp-el{level}"
            with subprocess.Popen([
                "qemu-system-aarch64", "-machine", f"virt,gic-version=3,virtualization={virtualization}",
                "-cpu", CPU, "-m", "4096", "-display", "none", "-serial", "none",
                "-dtb", str(machine_dtb),
                "-monitor", "none", "-qmp", f"unix:{endpoint},server=on,wait=off",
                "-device", f"loader,file={firmware},addr={KERNEL_ADDRESS:#x},force-raw=on",
                "-device", f"loader,file={fixture},addr={DTB_ADDRESS:#x},force-raw=on",
                "-device", f"loader,file={entry},addr={TEST_ENTRY_ADDRESS:#x},force-raw=on,cpu-num=0",
                "-device", f"loader,addr={BASE - 4:#x},data={CANARY:#x},data-len=4",
                "-device", f"loader,addr={BASE + END - 4:#x},data={CANARY:#x},data-len=4",
                "-device", f"loader,addr={BASE + END:#x},data={CANARY:#x},data-len=4",
            ]) as qemu:
                try:
                    check_pixels(qemu, endpoint, level)
                finally:
                    qemu.terminate()
            print(f"QEMU {CPU} EL{level}: verified every DXE stripe byte and both guards.")


if __name__ == "__main__":
    main()
