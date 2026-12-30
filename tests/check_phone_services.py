"""Exercise native BDS in QEMU or stop before real board interrupts are touched."""

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_phone_framebuffer import (CPU, FIXTURES, configure_case, hold_location,
                                     make_fixture, run_case, write_entry)


def put(path, node, name, *values, kind="x"):
    subprocess.run(["fdtput", "-t", kind, path, node, name, *values], check=True)


def virtual_devices(directory, tree, level):
    """Use this QEMU's actual GIC, timer and PSCI values, preserving the LK map."""
    machine = directory / f"virt-el{level}.dtb"
    mode = "on" if level == 2 else "off"
    if not machine.exists():
        subprocess.run([
            "qemu-system-aarch64", "-cpu", CPU, "-m", "4096", "-display", "none",
            "-machine", f"virt,gic-version=3,virtualization={mode},dumpdtb={machine}",
        ], check=True)
    for original, target, prop, kind in (
        ("/intc@8000000", "/interrupt-controller", "reg", "x"),
        ("/intc@8000000", "/interrupt-controller", "#interrupt-cells", "x"),
        ("/timer", "/timer", "interrupts", "x"),
        ("/psci", "/psci", "method", "s"),
    ):
        values = subprocess.check_output(
            ["fdtget", "-t", kind, machine, original, prop], text=True,
        ).split()
        put(tree, target, prop, *values, kind=kind)


def exercise(directory, firmware, board, mode):
    machine = directory / "machine.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                    FIXTURES / "a05m-base.dts"], check=True)
    template = directory / "template.dtb"
    make_fixture(board or machine, template)
    put(template, "/serial@11002000", "status", "disabled", kind="s")
    entry = directory / "entry.bin"
    fixture = directory / "services.dtb"
    levels = (1, 2) if mode == "board" else (int(mode[-1]),)
    for level in levels:
        # No virtual device exists at Samsung's GIC addresses. The board build
        # must stop before driver dispatch. Never claim a board BDS result.
        valid = ["hold-sec", "hold-mmu"]
        if mode != "board":
            valid.extend(["native", "split", "bad-tag", "no-reservation",
                          "other-owner", "relocate-pool", "padded-dtb"])
        rejected = ["wrong-map", "wrong-conduit", "multiple-conduits", "bad-timer",
                    "missing-timer", "disabled-psci", "wrong-gic-cells", "partial-gic"]
        if mode != "board":
            rejected.append("wrong-el")
        for case in valid + rejected:
            shutil.copyfile(template, fixture)
            use_virtual = mode != "board"
            if case == "wrong-map":
                use_virtual = not use_virtual
            if use_virtual:
                virtual_devices(directory, fixture, level)
            if case in valid:
                configure_case(fixture, case)
            elif case == "wrong-conduit":
                value = "smc" if mode == "qemu-el1" else "hvc"
                put(fixture, "/psci", "method", value, kind="s")
            elif case == "multiple-conduits":
                put(fixture, "/psci", "method", "smc", "hvc", kind="s")
            elif case == "partial-gic":
                reg = subprocess.check_output(
                    ["fdtget", "-t", "x", fixture, "/interrupt-controller", "reg"], text=True,
                ).split()
                reg[3] = f"{int(reg[3], 16) - 1:x}"
                put(fixture, "/interrupt-controller", "reg", *reg)
            elif case == "bad-timer":
                put(fixture, "/timer", "interrupts", "1", "b", "4")
            elif case == "missing-timer":
                subprocess.run(["fdtput", "-r", fixture, "/timer"], check=True)
            elif case == "disabled-psci":
                put(fixture, "/psci", "status", "disabled", kind="s")
            elif case == "wrong-gic-cells":
                put(fixture, "/interrupt-controller", "#interrupt-cells", "2")
            write_entry(entry, hold_location(firmware, case))
            actual_el = 3 - level if case == "wrong-el" else level
            run_case(directory, firmware, fixture, machine, entry, case, actual_el,
                     services=True, reject=case in rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--profile", choices=("board", "qemu-el1", "qemu-el2"), required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        exercise(Path(temporary), args.firmware.resolve(strict=True), args.dtb, args.profile)


if __name__ == "__main__":
    main()
