"""Check the SM-A055M joint CMD/DAT scan in the pinned Samsung module offline."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from check_emmc_link import check_controller
from check_msdc_clock_sources import Table, require, stock_file


def instructions(module, function):
    """Match only the named symbols from the exact file verified by stock_file."""
    lines = subprocess.check_output(["aarch64-linux-gnu-objdump", "-d", "--no-show-raw-insn",
                                     f"--disassemble={function}", module], text=True)
    result = {}
    for line in lines.splitlines():
        entry = re.fullmatch(r"\s*([0-9a-f]+):\s+(.+)", line)
        if entry:
            result[int(entry[1], 16)] = " ".join(entry[2].split("//")[0].split())
    require(result, "Missing " + function)
    return result


def joint_scans(ops):
    scans = []
    for call, instruction in ops.items():
        if not instruction.endswith("<mmc_send_tuning>"):
            continue
        if not ops.get(call - 28, "").endswith("<msdc_set_cmd_delay>"):
            continue
        if not ops.get(call - 16, "").endswith("<msdc_set_data_delay>"):
            continue
        index = re.fullmatch(r"mov w1, w([0-9]+)", ops[call - 32])
        require(index and ops[call - 20] == ops[call - 32], "Delay indices differ")
        reg = "x" + index[1]
        require(ops[call - 48] == f"mov {reg}, xzr" and
                ops[call + 12] == f"add {reg}, {reg}, #0x1" and
                ops[call + 20] == f"cmp {reg}, #0x40" and
                ops[call + 28].startswith(f"b.ne {call - 36:x} "), "Unexpected tuning loop")
        scans.append({"send_tuning_text_offset": hex(call), "first": 0, "last": 63})
    require(len(scans) == 2, "Expected two joint scans in the pinned build")
    return scans


def fields(ops, shift):
    """Check the saturation, second-stage threshold and field constants.

    This checks the presence of the encoding in the TOP branch, not whether
    the phone selected this branch on a particular boot.
    """
    lines = list(ops.values())
    end = next(i for i, op in enumerate(lines) if op.startswith("b ") and "delay+" in op)
    top = lines[:end]
    require("cmp w1, #0x1f" in top and any(op.startswith("subs ") and
            op.endswith(", w1, #0x20") for op in top), "Missing split at tap 32")
    require("cmp w19, #0x1f" in lines and any(op.endswith(", wzr, hi") for op in lines),
            "Missing secondary delay test")
    for bits in (31 << (shift + 5), 31 << shift):
        require(f"and w8, w0, #{0xffffffff ^ bits:#x}" in top, "Delay mask mismatch")
    for bit in (10 + shift, 11 + shift):
        require(any(op.endswith(f", #{1 << bit:#x}") for op in top), "Missing delay enable")
    return {"primary_shift": shift + 5, "secondary_shift": shift, "field_bits": 5,
            "primary_enable_bit": shift + 11, "secondary_enable_bit": shift + 10,
            "field_mask": hex(0xfff << shift)}


def inspect(dtb, folder):
    board = check_controller(dtb, folder)
    name = "mtk-mmc-mod.ko"
    data = stock_file(folder, name)
    path = folder / name
    scans = joint_scans(instructions(path, "msdc_execute_tuning"))
    cmd = fields(instructions(path, "msdc_set_cmd_delay"), 0)
    dat = fields(instructions(path, "msdc_set_data_delay"), 2)
    require(path.read_bytes() == data, "Module changed during audit")
    text = Table(data, ".text")
    require(all(text.refs[int(s["send_tuning_text_offset"], 16)] == "mmc_send_tuning"
                for s in scans), "Tuning call relocation mismatch")
    return {"hardware_test": False, "build": board["build"], "dtb_sha256": board["dtb_sha256"],
            "module_sha256": hashlib.sha256(data).hexdigest(), "joint_scans": scans,
            "top_cmd": cmd, "top_control": dat}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", required=True, type=Path)
    parser.add_argument("--modules", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = inspect(args.dtb, args.modules)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.CalledProcessError,
            ImportError) as exc:
        parser.error(str(exc) or "Unrecognized driver layout")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
