"""Summarize fixed, queue-depth-one One UI I/O. Run on the host, without ADB."""

import argparse
import json
from pathlib import Path
from statistics import median

CASES = (("sequential", 1048576, 256), ("sequential", 131072, 2048), ("random", 4096, 4096))
CANDIDATE = (("sequential", 1048576, 16), ("sequential", 131072, 128), ("random", 4096, 256))
TIMES = ("min_ns", "p50_ns", "p95_ns", "p99_ns", "max_ns")
FIELDS = {"round", "pattern", "size", "count", "wall_ns", "read_ns",
          "resident_pages_before_after", *TIMES}
WRITE_FIELDS = (FIELDS - {"read_ns"}) | {"write_ns", "fdatasync_ns", "verified_bytes"}


def summarize(samples, *, candidate=False, writes=False):
    if writes and not candidate:
        raise ValueError("Only the short reference includes a write test")
    fields = WRITE_FIELDS if writes else FIELDS
    cases = CANDIDATE if candidate else CASES
    if len(samples) != 3 * len(cases):
        raise ValueError("Expected three complete rounds")
    for i, sample in enumerate(samples):
        if not isinstance(sample, dict) or set(sample) != fields:
            raise ValueError("Unexpected benchmark fields")
        if any(type(sample[k]) is not int or sample[k] <= 0
               for k in fields - {"pattern", "resident_pages_before_after"}):
            raise ValueError("Missing or invalid measurement")
        if sample["round"] != 1 + i // 3 or (sample["pattern"], sample["size"], sample["count"]) != cases[i % 3]:
            raise ValueError("Unexpected workload or sample order")
        times = [sample[k] for k in TIMES]
        count = sample["count"]
        total = sample["write_ns" if writes else "read_ns"]
        ranks = [1, *((count * p + 99) // 100 for p in (50, 95, 99)), count]
        # The short 1 MiB workload has only 16 requests. Its p95, p99
        # and maximum must therefore denote exactly the same request.
        if (times != sorted(times) or any(a == b and t != u
                for a, b, t, u in zip(ranks, ranks[1:], times, times[1:]))):
            raise ValueError("Inconsistent nearest-rank percentiles")
        lower = times[-1] + sum(t * (b - a) for t, a, b in zip(times, ranks, ranks[1:]))
        upper = times[0] + sum(t * (b - a) for t, a, b in zip(times[1:], ranks, ranks[1:]))
        if not lower <= total <= upper or total > sample["wall_ns"]:
            raise ValueError("Inconsistent I/O time")
        if writes and sample["verified_bytes"] != count * sample["size"]:
            raise ValueError("Incomplete write verification")
        pages = sample["resident_pages_before_after"]
        if pages != [0, 0] or any(type(p) is not int for p in pages):
            raise ValueError("Cached sample")
    return median_rows(samples, cases, writes=writes)


def median_rows(samples, cases, *, writes=False):
    """Summarize rows after the caller has validated its own I/O evidence."""
    results = []
    for i, (pattern, size, count) in enumerate(cases):
        rounds = samples[i::len(cases)]
        iops = median(count * 1e9 / s["wall_ns"] for s in rounds)
        results.append({"pattern": pattern, "size": size, "MB_s": round(iops * size / 1e6, 3),
                        "MiB_s": round(iops * size / (1 << 20), 3), "iops": round(iops, 3),
                        **{k: median(s[k] for s in rounds) for k in TIMES[1:-1]}})
        if writes:
            results[-1]["fdatasync_ns"] = median(s["fdatasync_ns"] for s in rounds)
            results[-1]["MB_s_with_sync"] = round(median(
                count * size * 1000 / (s["wall_ns"] + s["fdatasync_ns"]) for s in rounds), 3)
    return results


def short_reference(operation):
    """Require the short test on the same logical range, including integrity checks."""
    if operation not in ("read", "write"):
        raise ValueError("Expected read or write")
    writes = operation == "write"
    path = Path(__file__).resolve().parents[1] / "docs/results" / f"android-emmc-{operation}.json"
    android = json.loads(path.read_text(encoding="utf-8"))
    rows = summarize(android["samples"], candidate=True, writes=writes)
    if (android["profile"] != ("emmc-write-reference" if writes else "emmc-read") or
            android["queue_depth"] != 1 or android["seed_per_round"] != 8191 or
            android["temporary_file_bytes"] != 256 * 1024**2 or android["median_of_rounds"] != rows):
        raise ValueError("Unexpected One UI reference")
    if writes:
        if (android["fdatasync"] != "after each row, outside per-request timings" or
                android["verified_bytes"] != sum(r["verified_bytes"] for r in android["samples"])):
            raise ValueError("Unexpected sync or verification policy")
    elif android["untimed_reference_bytes_per_round"] != 4096:
        raise ValueError("Unexpected read reference")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, help="stdout of a05_read_bench on the SM-A055M")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--candidate", action="store_true", help="validate the shorter --candidate-read-test")
    selection.add_argument("--candidate-write", action="store_true", help="validate --candidate-write-test")
    args = parser.parse_args()
    try:
        samples = [json.loads(line) for line in args.jsonl.read_text(encoding="utf-8").splitlines()]
        report = {"source": "Android userspace, F2FS, direct pread", "queue_depth": 1,
                  "temporary_file_bytes": 256 * 1024**2,
                  "median_of_rounds": summarize(samples, candidate=args.candidate or args.candidate_write,
                                                writes=args.candidate_write),
                  "samples": samples}
        if args.candidate_write:
            report.update(source="Android userspace, F2FS, direct pwrite", profile="emmc-write-reference",
                          seed_per_round=8191, fdatasync="after each row, outside per-request timings",
                          verified_bytes=sum(s["verified_bytes"] for s in samples))
        if args.candidate:
            report["profile"] = "emmc-read"
            report["untimed_reference_bytes_per_round"] = 4096
            report["seed_per_round"] = 8191
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
