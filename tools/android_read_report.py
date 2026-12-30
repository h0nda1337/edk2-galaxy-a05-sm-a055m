"""Summarize fixed, queue-depth-one One UI reads. Run on the host, without ADB."""

import argparse
import json
from pathlib import Path
from statistics import median

CASES = (("sequential", 1048576, 256), ("sequential", 131072, 2048), ("random", 4096, 4096))
CANDIDATE = (("sequential", 1048576, 16), ("sequential", 131072, 128), ("random", 4096, 256))
TIMES = ("min_ns", "p50_ns", "p95_ns", "p99_ns", "max_ns")
FIELDS = {"round", "pattern", "size", "count", "wall_ns", "read_ns",
          "resident_pages_before_after", *TIMES}


def summarize(samples, *, candidate=False):
    cases = CANDIDATE if candidate else CASES
    if len(samples) != 3 * len(cases):
        raise ValueError("Expected three complete rounds")
    for i, sample in enumerate(samples):
        if not isinstance(sample, dict) or set(sample) != FIELDS:
            raise ValueError("Unexpected benchmark fields")
        if any(type(sample[k]) is not int or sample[k] <= 0
               for k in FIELDS - {"pattern", "resident_pages_before_after"}):
            raise ValueError("Missing or invalid measurement")
        if sample["round"] != 1 + i // 3 or (sample["pattern"], sample["size"], sample["count"]) != cases[i % 3]:
            raise ValueError("Unexpected workload or sample order")
        times = [sample[k] for k in TIMES]
        if (times != sorted(times) or not times[0] * sample["count"] <= sample["read_ns"]
                <= times[-1] * sample["count"] or sample["read_ns"] > sample["wall_ns"]):
            raise ValueError("Inconsistent read time")
        if sample["resident_pages_before_after"] != [0, 0]:
            raise ValueError("Cached sample")
    results = []
    for i, (pattern, size, count) in enumerate(cases):
        rounds = samples[i::len(cases)]
        iops = median(count * 1e9 / s["wall_ns"] for s in rounds)
        results.append({"pattern": pattern, "size": size, "MB_s": round(iops * size / 1e6, 3),
                        "MiB_s": round(iops * size / (1 << 20), 3), "iops": round(iops, 3),
                        **{k: median(s[k] for s in rounds) for k in TIMES[1:-1]}})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, help="stdout of a05_read_bench on the SM-A055M")
    parser.add_argument("--candidate", action="store_true", help="validate the shorter --candidate-read-test")
    args = parser.parse_args()
    try:
        samples = [json.loads(line) for line in args.jsonl.read_text(encoding="utf-8").splitlines()]
        report = {"source": "Android userspace, F2FS, direct pread", "queue_depth": 1,
                  "temporary_file_bytes": 256 * 1024**2,
                  "median_of_rounds": summarize(samples, candidate=args.candidate),
                  "samples": samples}
        if args.candidate:
            report["profile"] = "emmc-read"
            report["untimed_reference_bytes_per_round"] = 4096
            report["seed_per_round"] = 8191
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
