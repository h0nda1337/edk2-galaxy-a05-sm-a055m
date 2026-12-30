"""Validate sanitized timing intervals from the SM-A055M. No USB, device paths or Perfetto required."""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from android_read_report import CANDIDATE, TIMES, summarize as file_summary
from check_emmc_sample import BUILD, random_pages, require
from qd1_limits import limits
from system_read_report import SYSTEM_LBA, FIRST, summarize as system_summary

MODES = ("system", "read", "write")
PAYLOAD_LBA = SYSTEM_LBA + FIRST * 8
LIMIT = 512 * 1024


def distribution(times):
    seq = sorted(times)
    n = len(seq)
    return {key: seq[rank - 1] for key, rank in zip(TIMES, (1, (n + 1) // 2, (95*n + 99) // 100,
                                                           (99*n + 99) // 100, n), strict=True)}


def pair_call(events, thread, begin, length, size, lba=None):
    """Issue must come from the helper. Completion may run on a different CPU.

    Each event contains (boot ns, tid, issue?, sector, sectors, error).
    Only relative times and lengths can reach the returned sample.
    """
    last = begin + length
    pending, complete = {}, []
    covered = []
    for tick, tid, issue, start, count, error in events:
        require(begin <= tick <= last, "Event outside syscall")
        if not issue and start not in pending:
            continue
        if issue and tid != thread:
            require(start not in pending, "Ambiguous issue")
            continue
        require(not error and start >= 0 and 0 < count <= LIMIT // 512, "Failed or invalid request")
        if issue:
            require(start not in pending and all(start + count <= a or start >= b for a, b in covered),
                    "Overlapping sector ranges")
            covered.append((start, start + count))
            pending[start] = (count, tick)
        else:
            n, first = pending.pop(start)
            require(count == n and first < tick, "Partial completion or timestamp error")
            complete.append([count * 512, first - begin, tick - begin])
    require(not pending and sum(r[0] for r in complete) == size, "Missing issue or completion")
    if lba is not None:
        require(min(a for a, b in covered) == lba and max(b for a, b in covered) == lba + size // 512,
                "Unexpected sectors for the factory control")
    return [length, *sorted(complete, key=lambda r: r[1])]


def sanitize(mode, logs, events):
    """Correlate in memory. Do not retain device addresses, absolute timestamps or identifiers."""
    require(mode in MODES and len(logs) == 9, "Expected a three-round trace")
    records = []
    events = sorted(events, key=lambda e: e[0])
    cursor, previous = 0, 0
    thread = logs[0]["tid"]
    require(type(thread) is int and thread > 0, "Invalid helper")
    for i, src in enumerate(logs):
        _, size, count = CANDIDATE[i % 3]
        require(src["tid"] == thread and src["size"] == size and len(src["begin_ns"]) == len(src["ns"]) == count,
                "Wrong call sequence")
        row = {k: v for k, v in src.items() if k not in ("tid", "begin_ns", "ns")}
        samples = []
        pages = list(random_pages())
        for j, (begin, length) in enumerate(zip(src["begin_ns"], src["ns"], strict=True)):
            require(type(begin) is int and type(length) is int and begin > 0 and begin >= previous and length > 0,
                    "Non-serial calls or wrong timer")
            previous = begin + length
            while cursor < len(events) and events[cursor][0] < begin:
                cursor += 1
            first = cursor
            while cursor < len(events) and events[cursor][0] <= previous:
                cursor += 1
            lba = PAYLOAD_LBA + (pages[j] * 8 if size == 4096 else j * size // 512)
            samples.append(pair_call(events[first:cursor], thread, begin, length, size,
                                     lba if mode == "system" else None))
        require(previous - src["begin_ns"][0] <= row["wall_ns"], "Row timer does not contain all calls")
        records.append({"mode": mode, "row": row, "calls": samples})
    summarize(records)
    return records


def check_intervals(sample, size):
    require(type(sample) is list and 2 <= len(sample) <= 1 + size // 4096, "Invalid call")
    length, *parts = sample
    require(type(length) is int and 0 < length < 10**9, "Invalid syscall time")
    total, first, last, active, overlap, prior = 0, length, 0, 0, 0, -1
    for part in parts:
        require(type(part) is list and len(part) == 3 and all(type(x) is int for x in part),
                "Invalid event fields")
        n, a, b = part
        require(n % 4096 == 0 and 4096 <= n <= LIMIT and 0 <= a < b <= length and a >= prior,
                "Unexpected transfer or timestamps")
        first, prior = min(first, a), a
        active += max(0, b - max(last, a))
        overlap += max(0, min(last, b) - a)
        last = max(last, b)
        total += n
    require(total == size, "Incomplete transfer")
    return dict(call=length, before_issue=first, issue_to_complete=last - first, after_complete=length - last,
                outside_span=length - (last - first), gap=last - first - active, overlap=overlap,
                issue_spread=prior - first)


def margin(target, wall, spans):
    """Hypothetical constant ns left per call if the observed block spans were reused exactly."""
    values = {"rate": (target["wall_ticks"] - median(wall)) // target["count"],
              "p50": target["p50_ticks"] - spans["p50_ns"],
              "p95": target["p95_ticks"] - spans["p95_ns"]}
    return {**values, "limiting": min(values, key=values.get), "minimum_ns": min(values.values())}


def summarize(records):
    require(type(records) is list and len(records) == 9, "Expected nine rows")
    mode = records[0]["mode"]
    require(mode in MODES, "Unknown workload")
    rows, metrics, all_parts = [], [], []
    for i, record in enumerate(records):
        require(set(record) == {"mode", "row", "calls"} and record["mode"] == mode, "Unexpected trace fields")
        _, size, count = CANDIDATE[i % 3]
        row = dict(record["row"])
        calls = record["calls"]
        require(type(calls) is list and len(calls) == count and row["size"] == size, "Bad trace workload")
        samples = [check_intervals(call, size) for call in calls]
        parts = [p[0] for call in calls for p in call[1:]]
        all_parts.append(parts)
        ns = [s["call"] for s in samples]
        if mode == "system":
            require("ns" not in row and row["super"][0] == len(parts), "System counters disagree with trace")
            row["ns"] = ns
        else:
            require(all(row.get(key) == value for key, value in distribution(ns).items()) and
                    sum(ns) == row.get("write_ns" if mode == "write" else "read_ns"), "Call times disagree")
        rows.append(row)
        stats = {key: distribution([s[key] for s in samples]) for key in samples[0]}
        stats["overlapping_calls"] = sum(s["overlap"] > 0 for s in samples)
        stats["span_total_ns"] = sum(s["issue_to_complete"] for s in samples)
        metrics.append(stats)
    if mode == "system":
        baseline = system_summary(rows)["median_of_rounds"]
    else:
        baseline = file_summary(rows, candidate=True, writes=mode == "write")
    summary = []
    targets = limits(10**9)[3 if mode == "write" else 0:][:3]
    for i, row in enumerate(baseline):
        selected = metrics[i::3]
        totals = Counter(n for parts in all_parts[i::3] for n in parts)
        medians = {key: {p: median(s[key][p] for s in selected) for p in ("p50_ns", "p95_ns")}
                   for key in selected[0] if isinstance(selected[0][key], dict)}
        require(all(medians["call"][p] == row[p] for p in ("p50_ns", "p95_ns")), "Broken percentiles")
        wall = [s["span_total_ns"] for s in selected]
        summary.append(dict(size=row["size"], calls=3 * CANDIDATE[i][2], MB_s=row["MB_s"],
                            request_bytes_and_counts={str(k): v for k, v in sorted(totals.items())},
                            overlapping_calls=sum(s["overlapping_calls"] for s in selected),
                            block_span_sums_ns=wall,
                            hypothetical_margin_ns=margin(targets[i], wall, medians["issue_to_complete"]),
                            **({"fdatasync_ns": row["fdatasync_ns"]} if mode == "write" else {}),
                            intervals=medians))
    return dict(model="SM-A055M", build=BUILD, mode=mode, goal_reference=False, clock="CLOCK_BOOTTIME",
                source="One UI, O_DIRECT. Perfetto block_rq_issue and block_rq_complete on mmcblk0",
                caller_queue_depth=1, aggregation="Median of three nearest-rank percentiles per interval",
                rows=summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path)
    args = parser.parse_args()
    try:
        result = summarize([json.loads(line) for line in args.jsonl.read_text(encoding="utf-8").splitlines()])
    except (OSError, TypeError, ValueError, KeyError, IndexError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
