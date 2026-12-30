"""Exercise native BDS in QEMU or stop before real board interrupts are touched."""

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

import expanded_memory
from check_phone_framebuffer import (CPU, FIXTURES, configure_case, hold_location,
                                     make_fixture, run_case, write_entry)


def put(path, node, name, *values, kind="x"):
    subprocess.run(["fdtput", "-t", kind, path, node, name, *values], check=True)


def read(tree, node, name, kind="x"):
    return subprocess.check_output(
        ["fdtget", "-t", kind, tree, node, name], text=True,
    ).split()


def check_board_model(directory, emulator):
    """Check the emulator independently of the tree passed to the firmware."""
    machine = directory / "model.dtb"
    subprocess.run([
        emulator, "-cpu", CPU, "-m", "4096", "-display", "none", "-nic", "none",
        "-machine", f"virt,gic-version=3,virtualization=on,dumpdtb={machine}",
    ], check=True)
    nodes = subprocess.check_output(["fdtget", "-l", machine, "/"], text=True).split()
    if ("intc@c000000" not in nodes or
            "arm,gic-v3" not in read(machine, "/intc@c000000", "compatible", "s") or
            read(machine, "/intc@c000000", "reg") != "0 c000000 0 40000 0 c040000 0 200000".split() or
            read(machine, "/psci", "method", "s") != ["smc"] or
            read(machine, "/timer", "interrupts") != "1 d 4 1 e 4 1 b 4 1 a 4 1 c 4".split()):
        raise ValueError("Expected a virt machine with the A05 GIC windows, timer PPIs and SMC")
    obj = directory / "prefix.o"
    binary = directory / "prefix.bin"
    subprocess.run(["aarch64-linux-gnu-as", "-o", obj, FIXTURES / "el2-to-el1.S"], check=True)
    subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", "-j", ".text", obj, binary],
                   check=True)
    return binary.read_bytes()


def virtual_devices(directory, tree, level):
    """Use this QEMU's actual GIC, timer and PSCI values, preserving the LK map."""
    machine = directory / f"virt-el{level}.dtb"
    mode = "on" if level == 2 else "off"
    if not machine.exists():
        subprocess.run([
            "qemu-system-aarch64", "-cpu", CPU, "-m", "4096", "-display", "none", "-nic", "none",
            "-machine", f"virt,gic-version=3,virtualization={mode},dumpdtb={machine}",
        ], check=True)
    for original, target, prop, kind in (
        ("/intc@8000000", "/interrupt-controller", "reg", "x"),
        ("/intc@8000000", "/interrupt-controller", "#interrupt-cells", "x"),
        ("/timer", "/timer", "interrupts", "x"),
        ("/psci", "/psci", "method", "s"),
    ):
        put(tree, target, prop, *read(machine, original, prop, kind), kind=kind)


def exercise(directory, firmware, board, mode, board_model=None, ram_shape="mblocks"):
    prefix = check_board_model(directory, board_model) if board_model else b""
    expanded = mode == "qemu-ram"
    board_gic = mode == "board" or expanded
    machine = directory / "machine.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                    FIXTURES / "a05m-base.dts"], check=True)
    template = directory / "template.dtb"
    make_fixture(board or machine, template, ram_shape)
    put(template, "/serial@11002000", "status", "disabled", kind="s")
    entry = directory / "entry.bin"
    fixture = directory / "services.dtb"
    levels = (1, 2) if board_gic else (int(mode[-1]),)
    for level in levels:
        # Stock virt has no GIC at the Samsung addresses. Only execute board
        # service drivers with a model which passed the independent DTB check.
        valid = ["hold-sec", "hold-mmu"]
        if not board_gic or board_model:
            valid.extend(["native", "split", "bad-tag", "no-reservation",
                          "other-owner", "relocate-pool", "padded-dtb",
                          "trim-high-bank", "omit-high-bank"])
        rejected = ["wrong-map", "wrong-conduit", "multiple-conduits", "bad-timer",
                    "missing-timer", "disabled-psci", "wrong-gic-cells", "partial-gic"]
        if expanded:
            valid.extend(expanded_memory.PASS)
            rejected.extend(expanded_memory.FAIL)
        if not board_gic:
            rejected.append("wrong-el")
        for case in valid + rejected:
            shutil.copyfile(template, fixture)
            use_virtual = not board_gic
            if case == "wrong-map":
                use_virtual = not use_virtual
            if use_virtual:
                virtual_devices(directory, fixture, level)
            if expanded:
                expanded_memory.prepare_lab(fixture, case)
            if case in valid and case not in expanded_memory.PASS:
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
            actual_el = 3 - level if case == "wrong-el" else level
            handoff = prefix if actual_el == 1 else b""
            write_entry(entry, hold_location(firmware, case), handoff)
            run_case(directory, firmware, fixture, machine, entry, case, actual_el,
                     services=True, reject=case in rejected,
                     emulator=board_model or "qemu-system-aarch64", prefix_size=len(handoff),
                     expanded=expanded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    expanded_memory.add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--profile", choices=("board", "qemu-el1", "qemu-el2", "qemu-ram"), required=True)
    parser.add_argument("--a05-emulator", type=Path,
                        help="Use a separate virt build with A05 GIC addresses for board or qemu-ram")
    args = parser.parse_args()
    if args.a05_emulator and args.profile not in ("board", "qemu-ram"):
        parser.error("--a05-emulator requires --profile board or qemu-ram")
    if args.profile == "qemu-ram" and not args.a05_emulator:
        parser.error("qemu-ram requires the separate --a05-emulator")
    with tempfile.TemporaryDirectory() as temporary:
        model = args.a05_emulator.resolve(strict=True) if args.a05_emulator else None
        exercise(Path(temporary), args.firmware.resolve(strict=True), args.dtb, args.profile, model,
                 args.ram_shape)


if __name__ == "__main__":
    main()
