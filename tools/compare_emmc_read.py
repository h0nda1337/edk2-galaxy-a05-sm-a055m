"""Compare an A05 eMMC panel transcript to the matched short Android read test.

This tool only processes text. A transcript cannot prove where it was
captured. Never use a virtual run to estimate device storage performance.
"""

import argparse
import json
from pathlib import Path
import re

from android_read_report import CANDIDATE, short_reference
from a05_gpt_report import identity
from read_emmc_photo import read_lines

LABELS = ("SEQ 1M", "SEQ 128K", "RND 4K")


def parse_three(lines):
    panel = identity(lines[0])
    if panel["method"] != "DMA":
        raise ValueError("Incomplete A05P9/P10/P11/P12/P14/P15 measurement")
    # The first P14 build did not print the counter. Accept archived
    # transcripts without the suffix, while identifying their missing rate.
    pll = panel.get("profile") == "emmc-pll"
    if pll or panel.get("profile") == "emmc-observe":
        if any(len(line) > 58 for line in lines):
            raise ValueError("P14/P15 panel exceeds 58 cells")
        suffix = re.search(r" NS F([0-9A-F]{8})$", lines[-1])
        panel["counter_hz"] = None
        if suffix:
            hz = int(suffix[1], 16)
            if not 10**6 <= hz <= 10**9:
                raise ValueError("P14/P15 counter outside the firmware limits")
            panel["counter_hz"] = hz
            lines = [*lines[:-1], lines[-1][:-10]]
    if pll:
        from check_msdc_pll import settings
        word = re.search(r" K([0-9A-F]{8})$", lines[1])
        other = re.search(r" D([0-7]) Z([1-9][0-9]{1,2})$", lines[2])
        if not (panel["counter_hz"] and word and other):
            raise ValueError("Incomplete P15 clock or header fields")
        size = int(other[2])
        if not 92 <= size <= 512 or bool(panel["variant"] & 1) != (size != 92):
            raise ValueError("P15 GPT header size differs from variant")
        panel["gpt_header_bytes"] = size
        panel["pll_observation"] = settings(int(word[1], 16), int(other[1]))
        lines[1] = lines[1][:word.start()]
        lines[2] = lines[2][:other.start()]
    rows = []
    for label, line, (pattern, size, count) in zip(LABELS, lines[1:], CANDIDATE, strict=True):
        match = re.fullmatch(label + r" ([0-9]{1,6})\.([0-9]{3}) MB/S P50 ([0-9]{1,10}) P95 ([0-9]{1,10}) NS", line)
        if not match:
            raise ValueError(f"Incomplete A05P9/P10/P11/P12/P14/P15 measurement: {label}")
        rate = int(match[1]) * 1000 + int(match[2])
        p50, p95 = int(match[3]), int(match[4])
        if rate <= 0 or not 0 < p50 <= p95 <= 10**9:
            raise ValueError(f"Invalid A05P9/P10/P11/P12/P14/P15 timing: {label}")
        # Each percentile and the rate are separate medians, so do not
        # assume the p50 and p95 came from one round. At least two of the
        # three rates and two of each latency must meet their own medians.
        for pct, latency in ((50, p50), (95, p95)):
            at_least = count - (count * pct + 99) // 100 + 1
            if rate * at_least * (latency - 1) >= count * size * 10**6:
                raise ValueError(f"Impossible A05P9/P10/P11/P12/P14/P15 throughput and p{pct}: {label}")
        rows.append(dict(pattern=pattern, size=size, count=count, MB_s=rate / 1000,
                         p50_us=p50 / 1000, p95_us=p95 / 1000))
    if panel.get("paired_system"):
        panel["timed_bytes_compared"] = 99 * 2**20
    return {**panel, "rounds": 3, "rows": rows}


def parse_panel(lines):
    lines = [" ".join(s.upper().split()) for s in lines if s.strip()]
    if any(s.startswith("STOP ") for s in lines):
        raise ValueError("The firmware stopped before a complete result")
    if len(lines) != 4:
        raise ValueError("Expected one header and all three rows")
    if lines[0].endswith(" X3"):
        return parse_three(lines)
    header = re.fullmatch(r"A05 EMMC (\d{8,10}) SECTORS (\d{1,4}\.\d) GIB (LEGACY|HS|HS200|HS400) (PIO|DMA) QD1",
                          lines[0])
    if not header:
        raise ValueError("Wrong header or queue depth")
    sectors, capacity, timing, method = header.groups()
    sectors = int(sectors)
    tenths = (sectors * 10 + 2**20) >> 21
    if not 21979136 + 34 <= sectors <= 0xffffffff or capacity != f"{tenths // 10}.{tenths % 10}":
        raise ValueError("Displayed capacity differs from the sector count")
    rows = []
    for label, line, (pattern, size, count) in zip(LABELS, lines[1:], CANDIDATE, strict=True):
        match = re.fullmatch(label + r" (\d{1,5}\.\d) MB/S P50 (\d{1,7}) US P95 (\d{1,7}) US", line)
        if not match:
            raise ValueError(f"Missing measurement or wrong units: {label}")
        rate, p50, p95 = float(match[1]), int(match[2]), int(match[3])
        if rate <= 0 or not 0 < p50 <= p95 <= 1000000:
            raise ValueError(f"Invalid read metrics: {label}")
        # Even the fastest possible other reads cannot make the transfer
        # shorter than this lower bound using the two nearest-rank values.
        k50, k95 = count // 2, (count * 95 + 99) // 100
        minimum_us = (k95 - k50) * (p50 - .5) + (count - k95 + 1) * (p95 - .5)
        if rate * minimum_us > count * size:
            raise ValueError(f"Throughput impossible for these percentiles: {label}")
        rows.append(dict(pattern=pattern, size=size, count=count, MB_s=rate, p50_us=p50, p95_us=p95))
    return dict(method=method, timing=timing, sectors=sectors, bytes=sectors * 512, rows=rows)


def compare(lines):
    panel = parse_panel(lines)
    reference = short_reference("read")
    for row, base in zip(panel["rows"], reference, strict=True):
        row["one_ui_MB_s"] = base["MB_s"]
        row["percent_android_rate"] = round(100 * row["MB_s"] / base["MB_s"], 2)
        for p in ("p50", "p95"):
            us = base[p + "_ns"] / 1000
            row["one_ui_" + p + "_us"] = us
            row[p + "_delta_us"] = round(row[p + "_us"] - us, 3)
        if panel.get("rounds") == 3:
            row["meets_read_target"] = (row["MB_s"] >= base["MB_s"] and row["p50_delta_us"] <= 0
                                        and row["p95_delta_us"] <= 0)
    if panel.get("rounds") == 3:
        panel["all_read_targets_met"] = all(row["meets_read_target"] for row in panel["rows"])
    if panel.get("paired_system"):
        from system_read_report import SAMPLES, summarize
        control = summarize([json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines()])
        panel["control_reference"] = "android-system-read.jsonl"
        panel["window_first_lba_factory"] = control["window_first_lba_factory"]
        for row, base in zip(panel["rows"], control["median_of_rounds"], strict=True):
            if (row["pattern"], row["size"]) != (base["pattern"], base["size"]):
                raise ValueError("System control workload mismatch")
            row["system_control"] = {
                "MB_s": base["MB_s"], "percent_of_control_rate": round(100 * row["MB_s"] / base["MB_s"], 2),
                "p50_us": base["p50_ns"] / 1000, "p95_us": base["p95_ns"] / 1000,
                "p50_delta_us": round(row["p50_us"] - base["p50_ns"] / 1000, 3),
                "p95_delta_us": round(row["p95_us"] - base["p95_ns"] / 1000, 3),
            }
    return {"source": "transcript, unverified origin", "queue_depth": 1,
            "reference": "android-emmc-read.json", **panel}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path, help="four lines, plain UTF-8 or decoded photo JSON")
    args = parser.parse_args()
    try:
        lines = read_lines(args.transcript)
        result = compare(lines)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
