"""Six isolated UEFI-to-DMA handoffs, with synthetic filesystems only."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from run_windows_board import ROOT, build, check, launch, medium, run, sha, trees
from check_windows_board import inspect

CASES = ("readback", "crc", "missing tail", "overrun", "HWO retained", "STOP timeout")


def exercise(edk2, firmware, binary, fault):
    with tempfile.TemporaryDirectory(prefix="a05-read-dma-") as name:
        folder = Path(name).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("A05_", "MTOOLS"))}
        env.update(HOME=str(folder), MTOOLSRC="/dev/null")
        (folder / "board.fd").write_bytes(firmware)
        trees(folder, binary, env)
        build(folder, edk2 / "MdePkg/Include", True, dma=fault)
        base = medium(folder, True, env)
        before = sha(base)
        launch(folder, binary, env, "overlay", dma=fault)
        run(folder, "qemu-img", "check", "-q", "-f", "qcow2", "test-cow.qcow2")
        run(
            folder,
            "qemu-img",
            "compare",
            "-q",
            "-f",
            "qcow2",
            "-F",
            "qcow2",
            base.name if fault else "expected.qcow2",
            "test-cow.qcow2",
        )
        check(sha(base) == before, "The synthetic base changed")
        print("PASS", CASES[fault], "disk and counters", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("edk2", "firmware", "emulator"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    edk2, binary = args.edk2.resolve(strict=True), args.emulator.resolve(strict=True)
    firmware = args.firmware.read_bytes()
    board = json.loads((ROOT / "docs/results/windows-virtual-board.json").read_bytes())
    check(
        not board["hardware_test"] and inspect(firmware, "overlay") == board["overlay"],
        "Expected the virtual Windows overlay firmware with matching code and ACPI",
    )
    for fault in range(len(CASES)):
        exercise(edk2, firmware, binary, fault)


if __name__ == "__main__":
    main()
