"""Verify integer trigger points without any emulated or real I/O."""

from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from android_read_report import short_reference
from qd1_limits import COUNTER, counter_hz, limits


class Limits(unittest.TestCase):
    def test_counter(self):
        data = json.loads(COUNTER.read_text(encoding="utf-8"))
        self.assertEqual((data["model"], data["build"]), ("SM-A055M", "A055MUBUGDZB2"))
        samples = data["samples"]
        self.assertEqual(counter_hz(samples), 13_000_000)
        for bad in (samples[:-1], samples + samples, [{}] * 3):
            with self.assertRaises(ValueError):
                counter_hz(bad)
        for delta in ({"ticks": 0}, {"ticks": 1_300_000}, {"ticks": 1_400_000}, {"hz": 26_000_000},
                      {"min_ns": 100_000_000}, {"max_ns": 100_000_000}, {"ticks": True}, {"extra": 1}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                counter_hz([samples[0], dict(samples[1], **delta), samples[2]])

    def test_inclusive_qd1_bounds(self):
        reference = short_reference("read") + short_reference("write")
        for hz in (10**6, 13_000_000, 62_500_000, 999_999_937, 10**9):
            for row, target in zip(limits(hz), reference, strict=True):
                total = row["size"] * row["count"] * hz
                at = row["wall_ticks"]
                minimum = Fraction(str(target["MB_s"]))
                self.assertGreaterEqual(Fraction(total, at * 10**6), minimum)
                self.assertLess(Fraction(total, (at + 1) * 10**6), minimum)
                for p in ("p50", "p95"):
                    at = row[p + "_ticks"]
                    maximum = target[p + "_ns"]
                    self.assertLessEqual(Fraction(at * 10**9, hz), maximum)
                    self.assertGreater(Fraction((at + 1) * 10**9, hz), maximum)
        with self.assertRaises(ValueError):
            short_reference("discard")
        for invalid in (True, 1e6, 999999, 10**9 + 1):
            with self.assertRaises(ValueError):
                limits(invalid)
