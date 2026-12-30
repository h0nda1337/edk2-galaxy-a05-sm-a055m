"""Check a complete P14 read panel against timer and bus limits.

No device access. Neither a syntactically valid transcript nor a plausible
result establishes that the run took place on a phone.
"""

import argparse
import json
from pathlib import Path

from check_emmc_link import MODES
from compare_emmc_read import compare
from qd1_limits import NS, limits
from read_emmc_photo import decode_cells


def link_bound(panel):
    """Upper bound only. The selectors expose neither PLL rates nor rail voltage."""
    link = panel["link_observation"]
    cfg = link["msdc_cfg"]
    mode = (cfg >> 20) & 3
    timing = panel["timing"]
    kind = int(panel["device_type"], 16)
    issues = []
    # This board has a verified 12-bit divider and an 8-bit host bus.
    if timing == "HS" and mode == 2:
        timing = "DDR52"
    if mode not in {"LEGACY": (0, 1), "HS": (0, 1), "DDR52": (2,),
                    "HS200": (0, 1), "HS400": (3,)}[timing]:
        issues.append("host_card_timing")
    required = {"HS": 0x03, "DDR52": 0x04, "HS200": 0x10, "HS400": 0x40}
    if timing in required and not kind & required[timing]:
        issues.append("mode_not_advertised_for_board")
    modes = {**MODES, "LEGACY": (26, 1), "HS": (52 if kind & 2 else 26, 1)}
    mhz, edges = modes[timing]
    source = link["selectors"][1]["input"]
    if source == "clk26m":
        # Conservative even with a divider. Never assume the live PLL rate.
        mhz = min(26, mhz)
    return dict(ckmod=mode, ckdiv=(cfg >> 8) & 0xfff, interpreted_timing=timing,
                clock_input=source, bus_ceiling_MB_s=mhz * edges, actual_card_hz=None,
                conflicts=issues)


def lat_ticks(ns, hz):
    # ceil(ticks * 1e9 / hz) = ns. With hz <= 1 GHz there is at most one
    # legal tick count, including when the clock is not a divisor of 1 GHz.
    ticks = ns * hz // NS
    if not (1 <= ticks <= hz and (ns - 1) * hz < ticks * NS <= ns * hz):
        return None
    return ticks


def rate_ticks(size, count, milli, hz):
    # The panel rounds the rate down to thousandths of decimal MB/s.
    numerator = size * count * hz
    lo = numerator // (1000 * (milli + 1)) + 1
    hi = min(numerator // (1000 * milli), 5 * hz)
    return [lo, hi] if lo <= hi else None


def row_check(row, goal, hz, ceiling):
    size, count = row["size"], row["count"]
    milli = round(row["MB_s"] * 1000)
    wall = rate_ticks(size, count, milli, hz)
    issues = []
    if wall is None:
        issues.append("rate_counter")
    # Floor instead of ceil allows the two timestamps to straddle a tick.
    single = max(1, size * hz // (ceiling * 10**6))
    minimum = size * count * hz // (ceiling * 10**6)
    ticks = {}
    if wall and wall[1] < minimum:
        issues.append("rate_bus")
    for p in (50, 95):
        name = f"p{p}"
        value = lat_ticks(round(row[name + "_us"] * 1000), hz)
        ticks[name] = value
        if value is None:
            issues.append(name + "_counter")
            continue
        if value < single:
            issues.append(name + "_bus")
        # Two rounds have latency >= this median and two have wall time
        # <= its median. At least one round is common to both sets. Do
        # this separately for each percentile, since the two rounds that
        # establish the p50 and p95 need not be the same.
        rank = (count * p + 99) // 100
        lower = (rank - 1) * single + (count - rank + 1) * max(single, value)
        if wall and lower > wall[1] and "rate_bus" not in issues:
            issues.append(name + "_row_time")
    return dict(size=size, count=count, wall_ticks=wall, p50_ticks=ticks["p50"], p95_ticks=ticks["p95"],
                minimum_payload_ticks=single, minimum_row_ticks=minimum, conflicts=issues,
                read_limits_ticks={key: goal[key] for key in ("wall_ticks", "p50_ticks", "p95_ticks")})


def audit(lines, hz=None):
    panel = compare(lines)
    if panel.get("profile") != "emmc-observe":
        raise ValueError("This audit requires P14 with three complete read rows")
    origin = "supplied for archived P14 transcript"
    if panel["counter_hz"] is not None:
        if hz is not None and hz != panel["counter_hz"]:
            raise ValueError("Supplied counter rate differs from the panel")
        hz = panel["counter_hz"]
        origin = "P14 transcript"
    if hz is None:
        raise ValueError("Missing counter suffix. Check for cropping or supply --counter-hz for an archived P14")
    bound = link_bound(panel)
    rows = [row_check(row, goal, hz, bound["bus_ceiling_MB_s"])
            for row, goal in zip(panel["rows"], limits(hz)[:3], strict=True)]
    # At least two wall times per row were at least the displayed median.
    # The remaining call set must still transfer its entire payload.
    conflicts = []
    if all(r["wall_ticks"] for r in rows):
        lower = sum(2*r["wall_ticks"][0] + r["minimum_row_ticks"] for r in rows)
        if lower > 12*hz:
            conflicts.append("rounds_deadline")
    consistent = not (bound["conflicts"] or conflicts or any(r["conflicts"] for r in rows))
    return dict(source=panel["source"], hardware_verified=False, counter_hz=hz,
                counter_source=origin, link=bound, rows=rows, conflicts=conflicts, passes_checks=consistent,
                meets_read_targets_if_confirmed=panel["all_read_targets_met"] if consistent else None)


def read_lines(path):
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() != ".json":
        return text.splitlines()
    data = json.loads(text)
    lines = data["lines"]
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ValueError("Expected a panel transcript")
    if "cells" in data and lines != decode_cells(data["cells"]):
        raise ValueError("Transcript differs from sampled glyphs")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", type=Path)
    parser.add_argument("--counter-hz", type=int, help="Check this rate against P14 or assume it for older P14 panels")
    args = parser.parse_args()
    try:
        report = audit(read_lines(args.panel), args.counter_hz)
    except (OSError, TypeError, ValueError, KeyError, IndexError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    if not report["passes_checks"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
