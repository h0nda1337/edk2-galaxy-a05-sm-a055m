"""Check the SM-A055M board and bound QD1 transfers without opening a block device."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from android_read_report import summarize
from check_msdc_clock_sources import ROOT, Table, require, stock_file
from read_emmc_photo import decode_cells

RESULTS = ROOT / "docs/results"
NODE = "/mmc@11230000"
MODES = {"DDR52": (52, 2), "HS200": (200, 1), "HS400": (200, 2)}


def read_report(name):
    return json.loads((RESULTS / (name + ".json")).read_text(encoding="utf-8"))


def check_controller(dtb, modules):
    """Check the host DT binding and linked compatible record in the pinned vendor module."""
    require(dtb.is_file() and (modules / "mtk-mmc-mod.ko").is_file(), "Expected regular stock files")

    def get(option, *prop):
        return subprocess.check_output(["fdtget", *option, str(dtb), NODE, *prop], text=True).strip()

    def words(name):
        return [int(x, 16) for x in get(["-t", "x"], name).split()]

    compatible = get(["-t", "s"], "compatible")
    require(compatible == "mediatek,mt6768-mmc" and get(["-t", "s"], "status") == "okay"
            and words("reg") == [0, 0x11230000, 0, 0x10000, 0, 0x11cd0000, 0, 0x1000]
            and words("host-index") == [0], "Unexpected MMC host")
    flags = ("non-removable", "no-sd", "no-sdio", "cap-mmc-highspeed",
             "mmc-ddr-1_8v", "mmc-hs200-1_8v", "mmc-hs400-1_8v")
    properties = set(get(["-p"]).splitlines())
    require(all(name in properties and not words(name) for name in flags), "Missing board capabilities")
    require(words("max-frequency") == [200000000] and words("bus-width") == [8],
            "Unexpected MMC clock or bus width")

    # AArch64 of_device_id on this build has compatible[128] at offset 64,
    # followed by its data pointer at 192. Resolve the relocation instead
    # of identifying a host by the presence of a string alone.
    module = Table(stock_file(modules, "mtk-mmc-mod.ko"), ".rodata")
    rows = module.rows("__mod_of__msdc_of_ids_device_table", 200)
    row, = (r for r in rows if module.data[r + 64:r + 192].split(b"\0")[0] == compatible.encode())
    target = module.pointer(row + 192, ".rodata")
    require(target in module.rows("mt6768_compat", 36), "Unexpected compatible table link")
    width = module.data[target]
    require(width == 12, "Unknown MSDC clock layout")
    return dict(build="A055MUBUGDZB2", dtb_sha256=hashlib.sha256(dtb.read_bytes()).hexdigest(),
                compatible=compatible, bus_bits=8, maximum_hz=200000000,
                modes_1v8=list(MODES), divider_bits=width)


def observed(board):
    capture = read_report("a05-clock-panel")
    lines = decode_cells(capture["cells"])
    trace = read_report("a05-clock-hardware")
    stop = trace["derived_from_control_flow"]
    require(lines == capture["lines"] and trace["profile"] == "emmc-clock"
            and trace["build"] == board["build"] and trace["model"] == "SM-A055M"
            and lines[0].endswith(" GIB HS PIO QD1") and stop["ext_csd_timing"] == 1
            and lines[1] == "STOP  GPT LAYOUT", "Unexpected A05P8 observation")
    match = re.fullmatch(r"CFG ([0-9A-F]{8})  MODE 1 CKPDN 0 RST 0 CKSTB 1", lines[2])
    require(match and int(match[1], 16) == int(stop["msdc_cfg_initial"], 16),
            "CFG differs from the A05P8 display")
    cfg = int(match[1], 16)
    require(board["divider_bits"] == 12 and cfg & 0x87 == 0x81 and (cfg >> 20) & 3 == 2,
            "Expected an initially gated DDR host")
    return dict(profile="emmc-clock", cfg=f"0x{cfg:08x}", mode=cfg & 1, ckmod=(cfg >> 20) & 3,
                ckdiv=(cfg >> 8) & 0xfff, hs_timing=1, inferred_mode="DDR52",
                actual_hz=None, card_device_type=None, measured_MB_s=None)


def bounds(op, row):
    # Require that the whole payload crosses the 8-bit bus inside each
    # timed call. Lower bounds ignore command, CRC, media and software time.
    size = row["size"]
    p50, p95 = row["p50_ns"], row["p95_ns"]
    milli = round(row["MB_s"] * 1000)
    require(op in ("read", "write") and size > 0 and 0 < p50 <= p95 and milli > 0,
            "Invalid reference")
    minimum = max(milli, (size * 10**6 + p50 - 1) // p50)
    limits = {}
    for mode, (mhz, edges) in MODES.items():
        rate = mhz * edges
        wire = (size * 1000 + rate - 1) // rate
        fails = [key for key, fail in (("rate", milli > rate * 1000),
                 ("p50", wire > p50), ("p95", wire > p95)) if fail]
        limits[mode] = dict(payload_min_ns=wire, excluded_by=fails)
    wire = limits["HS400"]["payload_min_ns"]
    remaining = dict(p50=p50 - wire, p95=p95 - wire, mean_from_rate=size * 10**6 // milli - wire)
    return dict(operation=op, size=size, required_MB_s_rounded_up=minimum / 1000,
                limits=limits, hs400_remaining_ns=remaining)


def report(board):
    require((board["bus_bits"], board["maximum_hz"], board["modes_1v8"]) == (8, 200000000, list(MODES)),
            "Only valid for the SM-A055M 8-bit host")
    rows = []
    for op, profile in (("read", "emmc-read"), ("write", "emmc-write-reference")):
        reference = read_report("android-emmc-" + op)
        medians = summarize(reference["samples"], candidate=True, writes=(op == "write"))
        require(reference["profile"] == profile and reference["queue_depth"] == 1
                and reference["seed_per_round"] == 8191 and reference["temporary_file_bytes"] == 2**28
                and reference["median_of_rounds"] == medians, "One UI reference mismatch")
        rows.extend(bounds(op, row) for row in medians)
    return dict(source="Wire-time lower bounds only, no EDK II timing measurement",
                board=board, inherited=observed(board), rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", type=Path, help="board.dtb with the stock overlay applied")
    parser.add_argument("--modules", type=Path, help="directory containing the original mtk-mmc-mod.ko")
    args = parser.parse_args()
    if bool(args.dtb) != bool(args.modules):
        parser.error("Supply both stock inputs or neither")
    try:
        if args.dtb:
            board = check_controller(args.dtb, args.modules)
        else:
            board = read_report("a05-emmc-link")["board"]
        print(json.dumps(report(board), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
