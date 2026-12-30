"""Offline interval, privacy and cutoff checks. No Perfetto or phone required."""

from copy import deepcopy
import json
from pathlib import Path
from statistics import median
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from android_read_report import CANDIDATE, short_reference
from capture_qd1_trace import MMC, block_events
from qd1_trace import MODES, PAYLOAD_LBA, check_intervals, pair_call, sanitize, summarize


class Trace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = ROOT / "docs/results"
        cls.traces = {}
        cls.reports = {}
        for mode in MODES:
            base = folder / ("oneui-trace-" + mode)
            cls.traces[mode] = [json.loads(s) for s in base.with_suffix(".jsonl").read_bytes().splitlines()]
            cls.reports[mode] = json.loads(base.with_suffix(".json").read_bytes())

    def test_all_actual_calls_and_tightest_bound(self):
        for mode, traces in self.traces.items():
            report = summarize(traces)
            self.assertEqual(self.reports[mode], report)
            self.assertFalse(report["goal_reference"])
            self.assertEqual(sum(r["calls"] for r in report["rows"]), 1200)
            self.assertEqual([r["overlapping_calls"] for r in report["rows"]], [48, 0, 0])
            reference = short_reference("write" if mode == "write" else "read")
            for r, target, (_, size, n) in zip(report["rows"], reference, CANDIDATE, strict=True):
                count = n * 3 * (2 if size == 2**20 else 1)
                self.assertEqual(r["request_bytes_and_counts"], {str(min(size, 2**19)): count})
                span = r["intervals"]["issue_to_complete"]
                for increment, expected in ((0, True), (1, False)):
                    extra = r["hypothetical_margin_ns"]["minimum_ns"] + increment
                    wall = median(r["block_span_sums_ns"]) + n * extra
                    ok = (size * n * 10**6 >= wall * round(1000 * target["MB_s"]) and
                          all(span[p] + extra <= target[p] for p in ("p50_ns", "p95_ns")))
                    self.assertEqual(ok, expected)
        self.assertEqual(self.reports["write"]["rows"][0]["hypothetical_margin_ns"]["minimum_ns"], -913846)

    def test_overlap_is_not_added_twice(self):
        self.assertEqual(check_intervals([120, [4096, 10, 90], [4096, 24, 72]], 8192),
                         dict(call=120, before_issue=10, issue_to_complete=80, after_complete=30,
                              outside_span=40, gap=0, overlap=48, issue_spread=14))
        self.assertEqual(check_intervals([120, [4096, 10, 30], [4096, 60, 100]], 8192)["gap"], 30)
        for bad in ([20, [4096, 0, 9]], [20, [8192, 1, 21]], [20, [8192, 3, 3]],
                    [20, [8192, -2, 3]], [20, [4096, 5, 9], [4096, 4, 19]], [20, [8192, True, 7]]):
            with self.assertRaises(ValueError):
                check_intervals(bad, 8192)

    def test_match_request_ranges_and_thread(self):
        start = 1000000
        base = PAYLOAD_LBA
        events = [(start + dt, tid, issue, base + delta, 1024, 0)
                  for dt, tid, issue, delta in ((1, 7, True, 0), (3, 7, True, 1024),
                                                (4, 9, False, 1024), (6, 11, False, 0))]
        # Ignore unrelated requests, including completions of earlier work.
        noise = [(start, 8, True, 100, 32, 0), (start + 1, 9, False, 300, 64, 0)]
        def pair(rows, lba=base):
            return pair_call(rows, 7, start, 10, 2**20, lba)
        self.assertEqual(pair(noise + events), [10, [524288, 1, 6], [524288, 3, 4]])
        for cut in range(len(events)):
            with self.assertRaises(ValueError):
                pair(events[:cut] + events[cut+1:])
        for index, field, value in ((2, 5, 1), (2, 4, 32), (0, 1, 8), (2, 0, start + 13),
                                    (1, 3, base + 1), (0, 4, 4096)):
            wrong = [list(e) for e in events]
            wrong[index][field] = value
            with self.assertRaises(ValueError):
                pair(wrong)
        with self.assertRaises(ValueError):
            pair(events, base + 1)

    def test_strip_absolute_times_process_and_addresses(self):
        records = self.traces["read"]
        logs, events, tick = [], [], 10**14
        for record in records:
            log = dict(record["row"], tid=77, begin_ns=[], ns=[])
            for length, *parts in record["calls"]:
                log["begin_ns"].append(tick)
                log["ns"].append(length)
                sector = 12345678
                for size, a, b in parts:
                    events.extend([(tick + a, 77, True, sector, size // 512, 0),
                                   (tick + b, 9, False, sector, size // 512, 0)])
                    sector += size // 512
                # Same counter tick at a return and the next invocation is legal.
                tick += length
            logs.append(log)
        self.assertEqual(sanitize("read", logs, events[::-1]), records)
        logs[0]["begin_ns"][1] -= 1
        with self.assertRaises(ValueError):
            sanitize("read", logs, events)

    def test_reject_extra_fields_and_bad_evidence(self):
        for mode in MODES:
            for change in ("tid", "begin_ns", "sector", "extra"):
                data = deepcopy(self.traces[mode])
                data[0]["row"][change] = 1
                with self.assertRaises(ValueError):
                    summarize(data)
            data = deepcopy(self.traces[mode])
            data[8]["calls"].pop()
            with self.assertRaises(ValueError):
                summarize(data)
        for mode, field, value in (("read", "read_ns", 5), ("write", "verified_bytes", 0),
                                   ("system", "super", [16, 32768, 0, 0])):
            data = deepcopy(self.traces[mode])
            data[0]["row"][field] = value
            with self.assertRaises(ValueError):
                summarize(data)

    def test_reject_trace_loss_or_mismatched_clock(self):
        def packet(phase):
            stats = SimpleNamespace(phase=phase, cpu_stats=[], failed_ftrace_events=[], unknown_ftrace_events=[],
                                    ftrace_parse_errors=[], atrace_errors="", exclusive_feature_error="")
            blk = SimpleNamespace(dev=MMC, rwbs="R", sector=77, nr_sector=8, bytes=4096, HasField=lambda _: True)
            ev = SimpleNamespace(timestamp=20, pid=99, block_rq_issue=blk, HasField=lambda _: True,
                                 WhichOneof=lambda _: "block_rq_issue")
            return SimpleNamespace(HasField=lambda _: True, ftrace_stats=stats,
                                   trace_stats=SimpleNamespace(buffer_stats=[]),
                                   ftrace_events=SimpleNamespace(event=[ev] if phase == 1 else [],
                                                                 lost_events=False, error=[], ftrace_clock=0))
        trace = SimpleNamespace(packet=[packet(1), packet(2)])
        self.assertEqual(block_events(trace, False), [(20, 99, True, 77, 8, 0)])
        for name in ("lost_events", "error", "ftrace_clock"):
            wrong = deepcopy(trace)
            setattr(wrong.packet[1].ftrace_events, name, 1)
            with self.assertRaises(ValueError):
                block_events(wrong, False)
        trace.packet.pop()
        with self.assertRaises(ValueError):
            block_events(trace, False)
