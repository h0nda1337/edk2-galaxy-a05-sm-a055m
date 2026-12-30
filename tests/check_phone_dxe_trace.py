"""Verify that EDK II dispatches the A05 diagnostic DXE driver in QEMU."""

import argparse
from pathlib import Path
import subprocess
import tempfile
import time

from qemu_signals import DIAGNOSTIC, verify_trace, wait_for_marker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, help="Factory base DTB with its overlay applied")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        trace = Path(directory) / "qemu.trace"
        qemu = [
            "qemu-system-aarch64", "-machine", "virt,virtualization=on",
            "-cpu", "cortex-a53", "-m", "1024", "-display", "none", "-serial", "none",
            "-kernel", str(args.firmware.resolve(strict=True)),
            "-dtb", str(args.dtb.resolve(strict=True)),
            "-d", "int,in_asm", "-D", str(trace),
        ]
        with subprocess.Popen(qemu) as process:
            try:
                wait_for_marker(process, trace, DIAGNOSTIC, time.monotonic() + 15)
            finally:
                process.terminate()
        verify_trace(trace, DIAGNOSTIC)
    print("The Galaxy A05 DXE diagnostic executed in QEMU with the factory DTB.")


if __name__ == "__main__":
    main()
