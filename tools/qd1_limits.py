"""Convert the measured One UI benchmarks to exact integer counter deadlines."""

import argparse
import json
from pathlib import Path

from android_read_report import CANDIDATE, short_reference

COUNTER = Path(__file__).resolve().parents[1] / "docs/results/android-counter.json"
NS = 10**9


def counter_hz(samples):
    """Cross-check EL0 frequency against three tightly bracketed raw-clock intervals."""
    if len(samples) != 3:
        raise ValueError("Expected three counter intervals")
    for s in samples:
        if (not isinstance(s, dict) or set(s) != {"hz", "ticks", "min_ns", "max_ns"} or
                not all(type(v) is int and v > 0 for v in s.values())):
            raise ValueError("Invalid counter interval")
        hz = s["hz"]
        if hz != samples[0]["hz"] or not 10**6 <= hz <= NS:
            raise ValueError("Invalid counter frequency")
        if not 99_000_000 <= s["min_ns"] <= s["max_ns"] <= s["min_ns"] + 100_000:
            raise ValueError("Raw-clock bracket too short, reversed or too wide")
        # Integer counter samples can straddle one tick. This check does
        # not add tolerance to the actual performance thresholds.
        if not s["min_ns"] * hz - NS <= s["ticks"] * NS <= s["max_ns"] * hz + NS:
            raise ValueError("Elapsed ticks outside the raw-clock bracket")
    return samples[0]["hz"]


def limits(hz):
    """Largest allowed elapsed ticks per row and nearest-rank request, inclusive."""
    if type(hz) is not int or not 10**6 <= hz <= NS:
        raise ValueError("Frequency outside the A05 driver's range")
    rows = []
    for op in ("read", "write"):
        for (_, size, n), r in zip(CANDIDATE, short_reference(op), strict=True):
            # Rounds.c floors milli-MB/s and rounds latency upward to ns.
            milli = round(r["MB_s"] * 1000)
            rows.append(dict(operation=op, size=size, count=n,
                             wall_ticks=size * n * hz // (milli * 1000),
                             p50_ticks=r["p50_ns"] * hz // NS,
                             p95_ticks=r["p95_ns"] * hz // NS))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group()
    args.add_argument("--samples", type=Path, help="three JSON lines from a05_counter")
    args.add_argument("--hz", type=int, help="what-if counter frequency, in Hz")
    opt = parser.parse_args()
    try:
        if opt.hz is not None:
            hz, source = opt.hz, "supplied counter frequency"
        else:
            if opt.samples:
                samples = [json.loads(s) for s in opt.samples.read_text(encoding="utf-8-sig").splitlines()]
            else:
                samples = json.loads(COUNTER.read_text(encoding="utf-8"))["samples"]
            hz, source = counter_hz(samples), "Android EL0 counter"
        print(json.dumps(dict(source=source, counter_hz=hz, maximum_ticks=limits(hz)), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
