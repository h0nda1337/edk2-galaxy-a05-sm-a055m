"""Recompute the RAM-only clock report without a device, compiler or firmware."""

import json
import unittest

from check_ram_write import clock_rows
from check_write_replay import (GOOD, MASK, RESULTS, ROWS, events, faults, margins,
                                recorded, synthetic, validate)

HZ = 13_000_000


def console(ranks):
    return [f"A05 RAM HZ {HZ}".encode(), *[
        f"A05 RAM T {i} {wall} {p50} {p95} {flush}".encode()
        for i, (wall, p50, p95, flush) in enumerate(ranks, 1)]]


class RamClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.digest, cls.calls, cls.blocks = recorded(HZ)
        cls.report = json.loads((RESULTS / "qemu-ram-clock.json").read_bytes())

    def test_controls_and_cleanup(self):
        saved = self.report
        self.assertEqual(saved["profile"], "qemu-shell")
        self.assertIs(saved["hardware_test"], False)
        self.assertEqual(saved["device_commands"], 0)
        self.assertEqual(set(saved["firmware_sha256"]), {"DEBUG", "RELEASE"})
        self.assertEqual(len(set(saved["firmware_sha256"].values())), 2)
        tests = saved["replay"]
        self.assertEqual(tests["jsonl_sha256"], self.digest)
        self.assertEqual(tests["counter_hz"], HZ)
        self.assertEqual(tests["complete_runs"], 7)
        self.assertIs(tests["successful_repeat_after_faults"], True)
        self.assertEqual(tests["counter_reads_per_success"], 2*1200+3*9)
        self.assertEqual(tests["verified_bytes_per_success"], 99*2**20)
        self.assertEqual(tests["expected_stops"], 16)
        faults_seen = [case[0] for case in faults(HZ, events(self.calls)[0])]
        self.assertEqual(tests["faults"], faults_seen)
        self.assertEqual(len(set(faults_seen)), 16)
        shell = saved["diskless_shell"]
        self.assertEqual(shell["levels"], [1, 2])
        self.assertEqual((shell["control_boots"], shell["timed_boots"], shell["untimed_boots"]), (32, 24, 8))
        self.assertEqual((shell["disks"], shell["timings_after_error"]), (0, 0))
        self.assertTrue(shell["maps_equal_to_control"])
        self.assertEqual((shell["verified_bytes"], shell["late_error_request"]), (99*2**20, 1200))
        self.assertEqual(shell["window_crc32"], "7DC8F87F")
        clocks = {f"{tree}-{shape}-timed": [62500000, 62500000]
                  for tree in ("board", "model") for shape in ("mblocks", "ranks", "contiguous")}
        clocks.update({f"{tree}-mblocks-plain": [None, None] for tree in ("board", "model")})
        self.assertEqual(shell["clock_hz_by_level_per_build"], clocks)

    def test_saved_times_and_wrap(self):
        for key, rows in (("calls", self.calls), ("block_span_only", self.blocks)):
            timestamps, ranks = events(rows)
            self.assertEqual(len(timestamps), 2427)
            self.assertEqual(sum(a > b for a, b in zip(timestamps, timestamps[1:])), 1)
            self.assertEqual((timestamps[2] - timestamps[1]) & MASK, rows[0][0][0])
            self.assertEqual((timestamps[34] - timestamps[33]) & MASK, rows[0][2])
            self.assertEqual((timestamps[33] - timestamps[0]) & MASK, rows[0][1])
            lines = [s.encode() for s in ROWS] + console(ranks) + [GOOD]
            self.assertEqual(validate(lines, HZ, ranks), self.report["replay"][key])
            with self.assertRaises(ValueError):
                validate(lines[:-1], HZ, ranks)
        self.assertEqual([r["minimum_margin_ticks"] for r in self.report["replay"]["block_span_only"]],
                         [-11880, 1435, 876])

    def test_sync_excluded_and_single_tick(self):
        for key in (None, "wall", "p50", "p95"):
            rows = synthetic(HZ, key)
            ranks = events(rows)[1]
            sync = [(t, w, 1) for t, w, _ in rows]
            changed = margins(events(sync)[1], HZ)
            for r, s in zip(margins(ranks, HZ), changed, strict=True):
                self.assertEqual(r["separate_flush_ticks"], HZ+124)
                self.assertEqual(s["separate_flush_ticks"], 1)
                self.assertEqual(r["margin_ticks_per_call"], s["margin_ticks_per_call"])
                self.assertEqual(list(r["margin_ticks_per_call"].values()),
                                 [-int(key == k) for k in ("wall", "p50", "p95")])

    def test_missing_and_impossible_results(self):
        ranks = events(self.calls)[1]
        good = console(ranks)
        self.assertEqual(clock_rows(good), (HZ, ranks))
        for first in (b"A05 RAM HZ 999999", b"A05 RAM HZ 1000000001", b"A05 RAM HZ 013000000"):
            with self.assertRaises(ValueError):
                clock_rows([first, *good[1:]])
        for row in (b"A05 RAM T 1 100 10 14 0", b"A05 RAM T 1 100 11 10 4",
                    b"A05 RAM T 1 100 10 14 4", b"A05 RAM T 1 100 1 1 65000001",
                    b"A05 RAM T 1 65000001 1 1 1", b"A05 RAM T 1 100 1 1 1 tail"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                clock_rows([good[0], row, *good[2:]])
        for bad in (good[:-1], good + [good[-1]], [*good[:2], *good[1:2], *good[3:]]):
            with self.assertRaises(ValueError):
                clock_rows(bad)
        with self.assertRaises(ValueError):
            events(self.calls[:-1])


if __name__ == "__main__":
    unittest.main()
