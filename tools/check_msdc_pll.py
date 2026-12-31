"""Offline checks of A055MUBUGDZB2 PLL fields. No access to a device."""

import argparse
from fractions import Fraction
import hashlib
import json
from math import ceil, floor
from pathlib import Path
import re
import struct
import subprocess

from check_msdc_clock_sources import (ROOT, Table, check_source, inspect_clocks,
                                      require, status_address, stock_file)

REF_HZ = 26_000_000
MASK = 0x073fffff
PCW_MASK = (1 << 22) - 1
FRAC = 14
VCO_LIMITS = (1_500_000_000, 3_800_000_000)
DDR_DIVISORS = (8, 12)
HS400_DIVISORS = (2, 4)


def settings(word, other):
    """Keep two hypotheses, even when the reported dividers agree."""
    require(not word & ~MASK and 0 <= other <= 7, "Unexpected CON1 bits")
    pcw = word & PCW_MASK
    require(pcw not in (0, PCW_MASK), "Invalid MSDCPLL frequency word")
    local = word >> 24
    base = REF_HZ * pcw

    def candidate(post):
        divisor = 1 << (FRAC + post)
        return dict(post_code=post, divider=1 << post, nominal_hz=(base + divisor - 1) // divisor)

    return dict(msdcpll_con1_masked=f"{word:08X}", pcw=pcw, reference_hz=REF_HZ,
                vco_in_descriptor_range=(VCO_LIMITS[0] << FRAC) <= base <= (VCO_LIMITS[1] << FRAC),
                same_register=candidate(local), vendor_descriptor=candidate(other),
                same_divider=local == other, measured_hz=None, selected_hz=None)


def verify_driver(folder):
    """Bind the table interpretation to named functions in the pinned ELF."""
    from check_hs200_board import instructions

    filename = "clk-common.ko"
    stock_file(folder, filename)
    register = instructions(folder / filename, "mtk_clk_register_plls")
    rate = instructions(folder / filename, "mtk_pll_recalc_rate")
    # The descriptor stride and the pointer stores link pd_reg (+88) to
    # object slot 32 and pcw_reg (+152) to slot 64. The two loads in
    # recalc_rate use those slots, with shifts from the same descriptor.
    for ops, markers in (
        (register, {0x17f0: "add x27, x27, #0xc0", 0x1870: "ldr w11, [x8, #152]",
                    0x1880: "ldp w13, w10, [x8, #88]", 0x1888: "add x11, x22, x11",
                    0x188c: "add x12, x22, x13", 0x1894: "stp x9, x12, [x0, #24]",
                    0x18a0: "stp x11, x12, [x0, #64]"}),
        (rate, {0x1c50: "ldr x0, [x0, #32]", 0x1c64: "ldr w22, [x8, #104]",
                0x1c68: "ldr x8, [x20, #64]", 0x1c80: "ldr w11, [x8, #156]",
                0x1c84: "ldp w9, w8, [x8, #144]", 0x1cd0: "lsr x9, x9, x22",
                0x1cdc: "and x9, x9, #0x7"})):
        require(all(ops.get(k) == value for k, value in markers.items()), "Unexpected PLL register layout")
    require(all(rate[k].endswith("<readl>") for k in (0x1c58, 0x1c70)), "Missing CON1 loads")


def verify_board(dtb, folder):
    from check_emmc_link import read_report

    board = read_report("a05-hs400-board")
    require(dtb.is_file() and hashlib.sha256(dtb.read_bytes()).hexdigest() == board["dtb_sha256"],
            "Expected the exact local A055MUBUGDZB2 tree after overlay 0")

    def get(node, field, kind="x"):
        items = subprocess.check_output(["fdtget", "-t", kind, dtb, node, field], text=True).split()
        return items if kind == "s" else [int(x, 16) for x in items]

    ap, osc = "/apmixed@1000c000", "/clocks/clk26m"
    require(get(ap, "compatible", "s") == ["mediatek,apmixed", "syscon"] and
            get(ap, "reg") == [0, 0x1000c000, 0, 4096] and get(ap, "#clock-cells") == [1] and
            get(osc, "compatible", "s") == ["fixed-clock"] and get(osc, "clock-frequency") == [REF_HZ] and
            get(osc, "#clock-cells") == [0], "Unexpected APMIXED or reference clock")
    require(get("/fhctl@1000ce00/map0/msdcpll", "fh-id") == [2], "Unexpected frequency hopping map")
    clocks = inspect_clocks(folder)
    require(clocks == read_report("msdc-clock-map") and clocks["gates"][1]["parents"][1] == "msdcpll_ck",
            "MSDC0 selector mismatch")
    verify_driver(folder)
    soc = Table(stock_file(folder, "clk-mt6768.ko"), ".rodata")
    check = Table(stock_file(folder, "clkchk-mt6768.ko"), ".data")
    root = soc.named("msdcpll_ck", "top_divs", 40)
    require(soc.refs[root + 16] == "msdcpll" and soc.word(root + 24) == soc.word(root + 28) == 1,
            "Unexpected fixed divider on MSDCPLL")
    msdc = soc.named("msdcpll", "plls", 192)
    mm = soc.named("mmpll", "plls", 192)
    pd = soc.word(msdc + 88)
    pcw = soc.word(msdc + 152)
    fmin, fmax = struct.unpack_from("<QQ", soc.data, msdc + 128)
    require((soc.word(msdc + 32), soc.word(msdc + 36), pd, pcw) == (0x33c, 0x348, 0x320, 0x340) and
            pd == soc.word(mm + 88) == soc.word(mm + 152) and
            (fmin, fmax) == VCO_LIMITS, "Unexpected MSDCPLL descriptor")
    require([soc.word(msdc + i) for i in (104, 144, 148, 156)] == [24, 22, 8, 0],
            "Unexpected divider or PCW bit positions")
    for name, offset in (("MMPLL_CON1", pd), ("MSDCPLL_CON1", pcw)):
        require(status_address(check, name) == 0x1000c000 + offset, "Clock checker disagrees for " + name)
    source = (ROOT / "A05Pkg/Drivers/A05Dxe/Observe.c").read_text(encoding="utf-8")
    check_source(clocks, source)
    reads = re.findall(r"MmioRead32 \(A05_APMIXED \+ (0x[0-9A-Fa-f]+)\)", source)
    require(reads == [hex(pcw), hex(pd)] and "MmioWrite" not in source and
            f"+ {pcw:#x}) & 0x{MASK:08X}U" in source and f"+ {pd:#x}) >> 24) & 7U" in source,
            "Unexpected firmware observation")
    return dict(build=board["build"], dtb_sha256=board["dtb_sha256"], reference_hz=REF_HZ,
                frequency_hopping_map_id=2, selector="msdcpll_ck", fixed_divisor=1,
                pcw_field=dict(register="MSDCPLL_CON1", address=hex(0x1000c000 + pcw),
                               shift=0, bits=22, fractional_bits=FRAC),
                descriptor_divider=dict(register="MMPLL_CON1", address=hex(0x1000c000 + pd),
                                        shift=24, bits=3),
                vco_descriptor_hz=[fmin, fmax], measured_hz=None)


def ddr_bounds(report):
    """Conditional lower bounds from the payload alone, allowing one extra tick."""
    link = report["link"]
    require(report["passes_checks"] and link["interpreted_timing"] == "DDR52" and
            link["ckdiv"] == 1 and link["clock_input"] == "msdcpll_ck",
            "Expected a consistent DDR52 panel on MSDCPLL with CKDIV=1")
    hz = report["counter_hz"]
    # 8 data lines, two edges. Ignore commands, framing and CRC. A reported
    # p50 must be attainable by at least one actual call, even across rounds.
    # The wall time may be any count within the rounded MB/s interval.
    limits = []
    for row in report["rows"]:
        for key, n, ticks in (("wall", row["count"], row["wall_ticks"][1]),
                              ("p50", 1, row["p50_ticks"]), ("p95", 1, row["p95_ticks"])):
            low = Fraction(row["size"] * n * hz, 2 * (ticks + 1))
            limits.append((low, row["size"], key, ticks))
    low, size, metric, ticks = max(limits)
    require(low <= 52_000_000, "Infeasible DDR52 payload timing")
    # The generic Linux DDR encoding right shifts the computed divisor.
    # CKDIV=1 alone does not identify which pre-shift value was used.
    return dict(minimum_integer_card_hz=ceil(low), mode_card_hz_max=52_000_000,
                payload_lower_bound_hz=[low.numerator, low.denominator],
                limiting_metric=dict(size=size, metric=metric, ticks=ticks, extra_tick=1),
                conditional_constant_source_hz={str(div): [ceil(div * low), div * 52_000_000] for div in DDR_DIVISORS},
                measured_hz=None)


def source_windows(bounds, plans):
    """Inclusive PCW ranges for each possible post code and DDR divisor."""
    lower = Fraction(*bounds["payload_lower_bound_hz"])
    unit = Fraction(1 << FRAC, REF_HZ)
    windows = []
    for code in range(8):
        scale = unit * (1 << code)
        for ddr in DDR_DIVISORS:
            first = max(ceil(unit * VCO_LIMITS[0]), ceil(scale * lower * ddr))
            last = min(floor(unit * VCO_LIMITS[1]), floor(scale * bounds["mode_card_hz_max"] * ddr))
            if first > last:
                continue
            fast = {}
            for div in HS400_DIVISORS:
                start = max(first, ceil(scale * plans["minimum_card_hz_ideal"] * div))
                end = min(last, floor(scale * plans["maximum_card_hz_dt"] * div))
                if start <= end:
                    fast[str(div)] = [start, end]
            windows.append(dict(post_code=code, ddr_divisor=ddr, pcw=[first, last], hs400_ideal_pcw=fast))
    overlap = any(a["post_code"] != b["post_code"] and
                  max(a["pcw"][0], b["pcw"][0]) <= min(a["pcw"][1], b["pcw"][1])
                  for i, a in enumerate(windows) for b in windows[:i])
    return dict(vco_descriptor_hz=list(VCO_LIMITS), inclusive_windows=windows,
                distinct_post_codes_can_both_fit=overlap)


def interpret(report):
    """Check possible paths against this panel only, never select a frequency."""
    from check_emmc_link import read_report

    bounds = ddr_bounds(report)
    pll = report["link"].get("pll_observation")
    plans = read_report("a05-hs400-board")["wire_limits"]
    windows = source_windows(bounds, plans)
    data = dict(conditional_ddr52=bounds, conditional_pcw=windows, pll=pll, selected_hz=None)
    if not pll:
        return data
    cases = {}
    for source in ("same_register", "vendor_descriptor"):
        # Use the exact rational value for comparisons at the endpoints.
        num = REF_HZ * pll["pcw"]
        den = (1 << FRAC) * pll[source]["divider"]
        lower = Fraction(*bounds["payload_lower_bound_hz"])
        matches = [div for div in DDR_DIVISORS if lower * div * den <= num <= bounds["mode_card_hz_max"] * div * den]
        feasible = [div for div in HS400_DIVISORS if plans["minimum_card_hz_ideal"] * div * den <= num
                    <= plans["maximum_card_hz_dt"] * div * den]
        cases[source] = dict(ddr52_compatible_source_divisors=matches, hs400_ideal_divisors=feasible)
    # The two separate wire checks above ignore the VCO limits. Include
    # them here and cross-check the inverted ranges against the direct test.
    compatible = []
    for source, case in cases.items():
        direct = case["ddr52_compatible_source_divisors"] if pll["vco_in_descriptor_range"] else []
        hits = [w for w in windows["inclusive_windows"] if w["post_code"] == pll[source]["post_code"]
                and w["pcw"][0] <= pll["pcw"] <= w["pcw"][1]]
        require([w["ddr_divisor"] for w in hits] == direct, "Inconsistent PCW interval")
        for hit in hits:
            fast = [int(d) for d, (start, end) in hit["hs400_ideal_pcw"].items() if start <= pll["pcw"] <= end]
            require(fast == case["hs400_ideal_divisors"], "Inconsistent HS400 interval")
        if hits:
            compatible.append(source)
    data["conditional_pcw"]["compatible_fields"] = compatible
    data["conditional_paths"] = cases
    data["gpt_header_bytes"] = report["link"]["gpt_header_bytes"]
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", type=Path)
    parser.add_argument("--modules", type=Path)
    parser.add_argument("--panel", type=Path, help="P14 or P15 text or decoded photo JSON")
    args = parser.parse_args()
    if bool(args.dtb) != bool(args.modules) or not (args.modules or args.panel):
        parser.error("Provide --panel or both --dtb and --modules, or all three")
    result = {"scope": "Offline consistency checks. No live clock measurement or frequency selection."}
    try:
        if args.modules:
            result["board"] = verify_board(args.dtb, args.modules)
        if args.panel:
            from audit_emmc_read import audit
            from read_emmc_photo import read_lines
            result["panel"] = interpret(audit(read_lines(args.panel)))
    except (OSError, ValueError, TypeError, KeyError, IndexError, ImportError, struct.error,
            subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
