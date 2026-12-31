"""Feed saved Android intervals to the actual AArch64 P14/P15 row timer, without I/O."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import subprocess
import tempfile

import check_rounds as timer
from audit_emmc_read import audit
from compare_emmc_read import compare
from inspect_fd import require
import qd1_trace
from qd1_limits import COUNTER, NS, counter_hz, limits
import system_read_report

RESULTS = timer.ROOT / "docs/results"
SOURCES = ("android-system-read", "oneui-trace-system", "oneui-trace-read")


def to_ticks(ns, hz):
    # The difference of two ns timestamps rounded at their endpoints
    # can differ by < 1 ns from the corresponding elapsed ticks. At the
    # phone's counter frequency the admissible tick is unique.
    require(type(ns) is int and ns > 0 and type(hz) is int and 10**6 <= hz < NS//2,
            "Bad interval or ambiguous frequency")
    ticks = (ns*hz + NS//2) // NS
    require(ticks > 0 and abs(ticks*NS - ns*hz) < hz, "Interval not on the assumed counter grid")
    return ticks


def rows_for(name, hz):
    require(name in SOURCES, "Only read controls can be replayed as reads")
    data = (RESULTS / (name + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
    rows = [json.loads(line) for line in data.splitlines()]
    control = name == "android-system-read"
    summary = system_read_report.summarize(rows) if control else qd1_trace.summarize(rows)
    require(json.loads((RESULTS / (name + ".json")).read_bytes()) == summary,
            "Recompute the official control report before using these samples")
    if not control:
        require(summary["mode"] == name.removeprefix("oneui-trace-"), "Mixed trace workload")
    calls, spans = [], []
    for entry in rows:
        row = entry if control else entry["row"]
        wall = to_ticks(row["wall_ns"], hz)
        if control:
            times = [to_ticks(v, hz) for v in entry["ns"]]
        else:
            parts = [qd1_trace.check_intervals(v, row["size"]) for v in entry["calls"]]
            times = [to_ticks(v["call"], hz) for v in parts]
            # Preserve overlap within a synchronous pread. One span runs
            # from first issue to last completion, including any gap.
            io = [to_ticks(v["issue_to_complete"], hz) for v in parts]
            require(all(a <= b for a, b in zip(io, times, strict=True)), "Block span exceeds call")
            spans.append((io, sum(io)))
        require(sum(times) <= wall, "Calls exceed row time")
        calls.append((times, wall))
    groups = {"calls": calls}
    if spans:
        groups["block_span_only"] = spans
    return hashlib.sha256(data).hexdigest(), groups


def check_output(records, lines, hz, profile="emmc-observe"):
    """Check observed binary text against the input ticks and independent limits."""
    analysis = audit(lines, hz)
    require(analysis["passes_checks"] and analysis["counter_source"] == timer.HEADERS[profile][3:6] + " transcript",
            "Timer or link audit failed")
    measured = compare(lines)["rows"]
    output = []
    for i, goal in enumerate(limits(hz)[:3]):
        timed = records[i::3]
        n = goal["count"]
        wall = median(total for _, total in timed)
        row = analysis["rows"][i]
        require(row["wall_ticks"][0] <= wall <= row["wall_ticks"][1], "Rate outside rounding interval")
        slack = {"rate": (goal["wall_ticks"] - wall) // n}
        # Verify the two actual ranks independently from Rounds.c.
        for p, rank in (("p50", n//2), ("p95", (n*95+99)//100)):
            ticks = median(sorted(calls)[rank-1] for calls, _ in timed)
            require(ticks == row[p + "_ticks"], "Different nearest-rank latency")
            slack[p] = goal[p + "_ticks"] - ticks
        require((min(slack.values()) >= 0) == measured[i]["meets_read_target"], "Incorrect target flag")
        output.append(dict(size=goal["size"], calls=3*n, median_wall_ticks=wall,
                           p50_ticks=row["p50_ticks"], p95_ticks=row["p95_ticks"],
                           margin_ticks_per_call=slack, limiting=min(slack, key=slack.get),
                           minimum_margin_ticks=min(slack.values())))
    return output


def replay(exe, hz, records, label, profile):
    data, expected = timer.trace(profile, hz, recorded=records)
    result = subprocess.run(["qemu-aarch64", exe], input=data, stdout=subprocess.PIPE,
                            check=True, timeout=60)
    lines = result.stdout.decode("ascii").splitlines()
    require(lines == expected, f"Unexpected {profile} read timer output for {label}")
    panel = [timer.HEADERS[profile], *(s[2:] for s in lines[-4:-1])]
    return check_output(records, panel, hz, profile)


def add_cost(records, extra):
    """Add a nonnegative per-call cost inside the timer and row clock alike."""
    require(len(extra) == 3 and all(type(t) is int and t >= 0 for t in extra), "Bad per-call cost")
    return [([t + extra[i % 3] for t in calls], wall + extra[i % 3]*len(calls))
            for i, (calls, wall) in enumerate(records)]


def run(exe, hz, profile):
    reports = {}
    for name in SOURCES:
        digest, cases = rows_for(name, hz)
        reports[name] = {"jsonl_sha256": digest}
        for mode, records in cases.items():
            rows = replay(exe, hz, records, f"{name}, {mode}", profile)
            reports[name][mode] = rows
            if mode != "block_span_only":
                continue
            # Check a whole-tick boundary on the binary itself. Never shorten
            # an observed transfer to make it meet the target.
            margins = [r["minimum_margin_ticks"] for r in rows]
            for increment in (0, 1):
                extra = [m + increment if m >= 0 else 0 for m in margins]
                bound = replay(exe, hz, add_cost(records, extra), f"{name}, boundary + {increment}", profile)
                for row, limit, cost, actual in zip(rows, margins, extra, bound, strict=True):
                    require(actual["minimum_margin_ticks"] == limit - cost, "Wrong timer boundary")
                    if limit >= 0:
                        row.setdefault("boundary_meets_target", []).append(actual["minimum_margin_ticks"] >= 0)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fd", type=Path, help="P14/P15 RELEASE FD with its build tree")
    parser.add_argument("--edk2", type=Path, required=True)
    args = parser.parse_args()
    hz = counter_hz(json.loads(COUNTER.read_bytes())["samples"])
    with tempfile.TemporaryDirectory() as temp:
        exe = Path(temp) / "replay"
        info = timer.link(args.edk2, args.fd, exe)
        require(info.profile in timer.HEADERS, "Expected the P14/P15 read timer")
        reports = run(exe, hz, info.profile)
    print(json.dumps(dict(hardware_test=False, profile=info.profile, firmware_sha256=info.sha256,
                          input="Saved One UI intervals with synthetic Block I/O and link header",
                          synthetic_panel_header=timer.HEADERS[info.profile],
                          assumed_counter_hz=hz, device_commands=0, sources=reports), indent=2))


if __name__ == "__main__":
    main()
