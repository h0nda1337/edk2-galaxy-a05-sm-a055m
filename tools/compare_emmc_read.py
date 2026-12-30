"""Compare an A05 eMMC panel transcript to the matched short Android read test.

This tool only processes text. A transcript cannot prove where it was
captured. Never use a virtual run to estimate device storage performance.
"""

import argparse
import json
from pathlib import Path
import re

from android_read_report import CANDIDATE, summarize

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/results/android-emmc-read.json"
LABELS = ("SEQ 1M", "SEQ 128K", "RND 4K")


def parse_panel(lines):
    lines = [" ".join(s.upper().split()) for s in lines if s.strip()]
    if any(s.startswith("STOP ") for s in lines):
        raise ValueError("The firmware stopped before a complete result")
    if len(lines) != 4:
        raise ValueError("Expected one header and all three rows")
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
    android = json.loads(REFERENCE.read_text(encoding="utf-8"))
    reference = summarize(android["samples"], candidate=True)
    if (android.get("profile") != "emmc-read" or android["queue_depth"] != 1 or
            android["seed_per_round"] != 8191 or android["untimed_reference_bytes_per_round"] != 4096 or
            android["median_of_rounds"] != reference):
        raise ValueError("Unexpected One UI reference")
    for row, base in zip(panel["rows"], reference, strict=True):
        row["one_ui_MB_s"] = base["MB_s"]
        row["percent_android_rate"] = round(100 * row["MB_s"] / base["MB_s"], 2)
        for p in ("p50", "p95"):
            us = base[p + "_ns"] / 1000
            row["one_ui_" + p + "_us"] = us
            row[p + "_delta_us"] = round(row[p + "_us"] - us, 3)
    return {"source": "transcript, unverified origin", "queue_depth": 1,
            "reference": REFERENCE.name, **panel}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path, help="four lines, plain UTF-8, as shown on the A05")
    args = parser.parse_args()
    try:
        result = compare(args.transcript.read_text(encoding="utf-8-sig").splitlines())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
