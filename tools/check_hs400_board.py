"""Check the SM-A055M high-speed eMMC prerequisites on the PC only.

This reads public reports, the stock DTB and linked module metadata.
It neither selects a clock nor accesses the card, PMIC or controller.
"""

import argparse
import io
import json
from pathlib import Path
import subprocess

from check_emmc_link import NODE, check_controller, read_report, report as link_report
from check_msdc_clock_sources import Table, inspect_clocks, require, stock_file


def pad_fields(raw):
    # The board has a second register window. Use EMMC50_PAD_DS_TUNE
    # from the TOP block, not PAD_DS_TUNE on the main host page.
    require(raw >= 0 and not raw & ~0x17c1f, "Unknown TOP data strobe fields")
    return {"initial_word": f"0x{raw:08x}", "select": (raw >> 16) & 1,
            "dly1": (raw >> 10) & 31, "dly3": raw & 31}


def parents(folder):
    metadata = inspect_clocks(folder)
    require(metadata == read_report("msdc-clock-map"), "The source clock tables changed")
    soc = Table(stock_file(folder, "clk-mt6768.ko"), ".rodata")
    dividers = {soc.refs[p + 8]: (soc.refs[p + 16], soc.word(p + 24), soc.word(p + 28))
                for p in soc.rows("top_divs", 40)}
    gate, = (g for g in metadata["gates"] if g["id"] == 76)
    paths = []
    for index, name in enumerate(gate["parents"]):
        parent = name
        ratio = 1
        seen = set()
        while parent not in ("clk26m", "msdcpll", "mainpll", "univ2pll"):
            require(parent in dividers and parent not in seen, "Missing or circular clock path")
            seen.add(parent)
            parent, mul, div = dividers[parent]
            require(mul == 1 and 0 < div <= 32, "Unrecognized fixed divider")
            ratio *= div
        paths.append({"index": index, "name": name, "root": parent, "denominator": ratio})
    return paths


def driver_calls(folder):
    """Resolve external calls in named functions of this exact vendor driver."""
    from elftools.elf.elffile import ELFFile

    image = ELFFile(io.BytesIO(stock_file(folder, "mtk-mmc-mod.ko")))
    symbols = image.get_section_by_name(".symtab")
    calls = [(r["r_offset"], symbols.get_symbol(r["r_info_sym"]).name)
             for r in image.get_section_by_name(".rela.text").iter_relocations()
             if r["r_info_type"] == 283]  # R_AARCH64_CALL26
    expected = {"msdc_execute_tuning": "mmc_send_tuning",
                "msdc_execute_hs400_tuning": "mmc_get_ext_csd",
                "msdc_drv_probe": "regulator_set_voltage",
                "msdc_runtime_resume": "regulator_set_voltage",
                "msdc_runtime_suspend": "regulator_set_voltage"}
    for func, callee in expected.items():
        symbol, = symbols.get_symbol_by_name(func)
        start = symbol["st_value"]
        require(symbol["st_info"]["type"] == "STT_FUNC" and
                image.get_section(symbol["st_shndx"]).name == ".text" and
                any(name == callee and start <= off < start + symbol["st_size"] for off, name in calls),
                f"Unexpected driver call graph in {func}")
    return expected


def clock_budget():
    linked = read_report("a05-emmc-link")
    require(link_report(linked["board"]) == linked, "Recompute the One UI limits first")
    # 8 lanes, two payload bytes per DDR clock. Published wire-rate
    # requirements are rounded up to 0.001 MB/s. This ignores overhead.
    minimum = max(round(r["required_MB_s_rounded_up"] * 1000) for r in linked["rows"]) * 500
    maximum = linked["board"]["maximum_hz"]
    require(0 < minimum <= maximum, "No feasible ideal bus rate")
    return {"minimum_card_hz_ideal": minimum, "maximum_card_hz_dt": maximum,
            "source_hz_if_div2": [2 * minimum, 2 * maximum],
            "source_hz_if_div4": [4 * minimum, 4 * maximum]}


def inspect_board(tree, folder):
    board = check_controller(tree, folder)
    require(board == read_report("a05-emmc-link")["board"], "Wrong DTB revision")

    def get(node, prop, kind="x"):
        return subprocess.check_output(["fdtget", "-t", kind, tree, node, prop], text=True).split()

    def words(node, prop):
        return [int(val, 16) for val in get(node, prop)]

    def single(node, prop):
        val, = words(node, prop)
        return val

    require(get(NODE, "clock-names", "s") == ["source", "hclk", "source_cg", "crypto_clk"]
            and words(NODE, "clocks") == [8, 60, 7, 28, 7, 76, 7, 68], "Unexpected clock inputs")
    require(get(NODE, "pinctrl-names", "s") == ["default", "state_uhs", "pull_down"], "Unknown pin states")
    mux = {"pins_cmd_dat": [0x7b01, 0x8001, 0x7d01, 0x8401, 0x7e01, 0x8101, 0x7f01, 0x8201, 0x7a01],
           "pins_clk": [0x7c01], "pins_ds": [0x8301], "pins_rst": [0x8501]}
    for index, suffix in enumerate(("mmc0default", "mmc0@0")):
        state = "/pinctrl/" + suffix
        require(single(NODE, f"pinctrl-{index}") == single(state, "phandle"), "Unexpected pinctrl link")
        for group, pins in mux.items():
            node = f"{state}/{group}"
            bias, value = ("up", 101) if group in ("pins_cmd_dat", "pins_rst") else ("down", 102)
            require(words(node, "pinmux") == pins and single(node, "drive-strength") == 4
                    and not words(node, "input-enable") and single(node, "input-schmitt-enable") == 1
                    and single(node, "bias-pull-" + bias) == value, "Unexpected " + node)

    def supply(node, prop, name):
        require(single(NODE, prop) == single(node, "phandle") and
                get(node, "regulator-name", "s") == [name], "Wrong supply for " + name)
        return [single(node, f"regulator-{k}-microvolt") for k in ("min", "max")]

    core = supply("/dvfsrc@10012000/dvfsrc-vcore", "dvfsrc-vcore-supply", "dvfsrc-vcore")
    emmc = supply("/pwrap@1000d000/mt6358-pmic/mt6358regulator/ldo_vemc", "vmmc-supply", "vemc")
    requested = single(NODE, "req-vcore")
    require(core[0] <= requested <= core[1], "Vcore request outside DT constraints")
    return {"source": "Static SM-A055M configuration. No live clocks, voltages or calibration measured.",
            "build": board["build"], "dtb_sha256": board["dtb_sha256"],
            "source_choices": parents(folder), "wire_limits": clock_budget(),
            "initial_top_ds": pad_fields(single(NODE, "hs400-ds-delay")),
            "default_and_uhs_pinmux": mux, "drive_strength_property": 4,
            "vcore_constraint_uv": core, "req_vcore_property": requested, "vmmc_constraint_uv": emmc,
            "call_sites": driver_calls(folder)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", required=True, type=Path)
    parser.add_argument("--modules", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = inspect_board(args.dtb, args.modules)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
