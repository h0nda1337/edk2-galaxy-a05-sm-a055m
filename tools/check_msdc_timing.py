"""Derive clock, HS200 edge and HS400 strobe fields offline for A055MUBUGDZB2.

Require the exact module, DT binding and both joint CMD/DAT loops. Nothing
loads a module, issues a card command or reads a live hardware register.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess

from check_hs200_board import inspect as inspect_pad, instructions
from check_msdc_clock_sources import Table, require, stock_file


def operand(ops, pc, prefix):
    word = re.fullmatch(re.escape(prefix) + r"#(0x[0-9a-f]+|[0-9]+)", ops[pc])
    require(word, f"Unexpected operand at {pc:#x}")
    return int(word[1], 0)


def check_ops(ops, expected):
    for pc, op in expected.items():
        require(ops[pc].split(" <")[0] == op, f"Unexpected operation at {pc:#x}")


def clock(ops, compat):
    # Only the layout selected by this module's 12-bit compatible record.
    require(len(compat) == 36 and compat[0] == 12, "Unexpected clock divider field")
    check_ops(
        ops,
        {
            0x306C: "cmp w25, #0x8",
            0x3078: "csel w8, w9, w8, eq",
            0x3080: "and w0, w0, w8",
            0x30AC: "lsr w27, w8, #2",
            0x30CC: "lsr w28, w9, #1",
            0x30D8: "cmp w21, #0xa",
            0x30E0: "cmp w26, w8, lsr #1",
            0x30E4: "b.cs 3158",
            0x30E8: "mov w25, #0x3",
            0x30F0: "mov w25, #0x2",
            0x312C: "lsr w8, w27, #1",
            0x314C: "lsr w8, w27, #2",
            0x316C: "cmp w25, #0x8",
            0x3178: "csel w8, w9, w8, eq",
            0x3180: "orr w0, w0, w8",
            0x318C: "mov w28, wzr",
            0x3190: "mov w25, #0x3",
            0x3194: "lsr w27, w8, #1",
            0x31D0: "mov w25, wzr",
            0x31D4: "mov w28, wzr",
            0x31E8: "and w0, w0, #0xfffffffd",
            0x31FC: "bl 6938",
            0x322C: "cmp w24, #0x8",
            0x3238: "csel w8, w9, w8, eq",
            0x3244: "lsl w8, w25, w8",
            0x3248: "csel w9, w10, w9, eq",
            0x3250: "and w9, w0, w9",
            0x3254: "orr w8, w8, w28, lsl #8",
            0x3258: "orr w0, w8, w9",
            0x3268: "bl 6938",
            0x3290: "tbnz w0, #7, 329c",
            0x3298: "b 3288",
        },
    )
    shift = operand(ops, 0x3230, "mov w8, ")
    fields = operand(ops, 0x323C, "mov w9, ") ^ 0xFFFFFFFF
    fast = operand(ops, 0x3170, "mov w8, ")
    require(shift == 8 + compat[0] and fields == (4 << shift) - 256, "CKMOD and CKDIV disagree")
    require(fast == 4 << shift and fast ^ operand(ops, 0x3070, "mov w8, ") == 0xFFFFFFFF, "HS400 select")
    return {
        "ckdiv_bits": compat[0],
        "ckdiv_shift": 8,
        "ckmod_shift": shift,
        "hs400_div2": hex(fast),
        "field_mask": hex(fields | fast),
        "stable_bit": 7,
        "output_bit": 1,
    }


def edges(ops, compat):
    # timing 9 (HS200) is outside 7..8. The nonzero byte at +8 chooses
    # the PATCH2 path even when byte +34 is zero on this assembly.
    require(len(compat) == 36 and compat[8] == 1 and compat[34] == 0, "Unknown edge selection")
    check_ops(
        ops,
        {
            0x4438: "ldrb w8, [x8, #34]",
            0x4444: "sub w8, w8, #0x7",
            0x4448: "cmp w8, #0x2",
            0x444C: "b.cs 470c",
            0x4724: "and w0, w0, w23",
            0x4738: "ldrb w9, [x8, #8]",
            0x473C: "cbnz w9, 47a8",
            0x47BC: "and w0, w0, w23",
            0x4A20: "ldrb w8, [x8, #34]",
            0x4A2C: "sub w8, w8, #0x7",
            0x4A30: "cmp w8, #0x2",
            0x4A34: "b.cs 4a44",
            0x4A5C: "orr w0, w0, w25",
            0x4A70: "ldrb w9, [x8, #8]",
            0x4A74: "cbnz w9, 4a98",
            0x4AAC: "orr w0, w0, w25",
        },
    )
    result = {}
    for name, clear_offset, set_offset, clear_mask, set_mask in (
        (
            "iocon",
            (0x441C, "add x22, x8, "),
            (0x4A04, "add x24, x8, "),
            (0x4428, "and w0, w0, "),
            (0x4A10, "orr w0, w0, "),
        ),
        (
            "patch0",
            (0x4710, "mov w8, "),
            (0x4A48, "mov w8, "),
            (0x470C, "mov w23, "),
            (0x4A44, "mov w25, "),
        ),
        (
            "patch2",
            (0x47A8, "mov w8, "),
            (0x4A98, "mov w8, "),
            (0x4734, "mov w23, "),
            (0x4A6C, "mov w25, "),
        ),
    ):
        offset = operand(ops, *clear_offset)
        mask = operand(ops, *set_mask)
        require(
            offset == operand(ops, *set_offset)
            and mask.bit_count() == 1
            and (mask ^ operand(ops, *clear_mask)) == 0xFFFFFFFF,
            "Joint edge mismatch",
        )
        result[name] = {"offset": hex(offset), "mask": hex(mask)}
    require(
        [(v["offset"], v["mask"]) for v in result.values()]
        == [("0x4", "0x2"), ("0xb0", "0x8"), ("0xb8", "0x2000000")],
        "Unexpected edge field",
    )
    return result


def strobe(ops, table):
    check_ops(
        ops,
        {
            0x50B4: "cmp w24, #0x20",
            0x50C0: "cbz x8, 50d4",
            0x50D0: "b 50e4",
            0x50EC: "lsl w8, w24, w26",
            0x50F0: "and w9, w0, w27",
            0x50F8: "orr w0, w9, w8",
            0x5108: "bl 0",
            0x52B0: "lsl w8, w21, w22",
            0x52B4: "and w9, w0, w23",
            0x52BC: "orr w0, w9, w8",
        },
    )
    require(table.refs[0x5108] == "mmc_get_ext_csd", "No EXT_CSD sample")
    for pc, dst, shift, mask in [(0x50C4, "x23", "w26", "w27"), (0x529C, "x20", "w22", "w23")]:
        require(
            operand(ops, pc, f"add {dst}, x8, ") == 12
            and operand(ops, pc + 4, f"mov {shift}, ") == 10
            and (operand(ops, pc + 8, f"mov {mask}, ") ^ 0xFFFFFFFF) == 31 << 10,
            "DS fields differ",
        )
    return {"top_offset": "0xc", "mask": "0x7c00", "shift": 10, "taps": 32, "sample": "EXT_CSD"}


def inspect(dtb, folder):
    pad = inspect_pad(dtb, folder)
    name = "mtk-mmc-mod.ko"
    data = stock_file(folder, name)
    ro = Table(data, ".rodata")
    (idx,) = ro.rows("mt6768_compat", 36)
    compat = ro.data[idx : idx + 36]
    path = folder / name
    result = {k: pad[k] for k in ("hardware_test", "build", "dtb_sha256", "module_sha256")}
    result.update(
        clock=clock(instructions(path, "msdc_ops_set_ios"), compat),
        hs200_joint_edges=edges(instructions(path, "msdc_execute_tuning"), compat),
        hs200_top={k: pad[k]["field_mask"] for k in ("top_cmd", "top_control")},
        hs400_top=strobe(instructions(path, "msdc_execute_hs400_tuning"), Table(data, ".text")),
    )
    require(path.read_bytes() == data, "Module changed during inspection")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", required=True, type=Path)
    parser.add_argument("--modules", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(args.dtb, args.modules), indent=2))
    except (
        OSError,
        ValueError,
        KeyError,
        StopIteration,
        subprocess.CalledProcessError,
        ImportError,
    ) as exc:
        parser.error(str(exc) or "Unexpected driver layout")
