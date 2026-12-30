"""Exact counter inversions and conservative wire-time bounds for P14."""

import json
from pathlib import Path
import tempfile
import unittest

from check_rounds import trace
from audit_emmc_read import audit, lat_ticks, rate_ticks, read_lines
from qd1_limits import NS, limits
from read_emmc_photo import panel_font

HEADER = "A05P14 122142720 H03 T57 R8 L03 C00300083 P0602 G2 V0 X3"
HZ = 13_000_000


def simulated(hz=HZ):
    output = trace("emmc-observe", hz)[1]
    return [HEADER, *(line[2:] for line in output[-4:-1])]


class CounterAudit(unittest.TestCase):
    def test_unique_ticks_and_rate_interval(self):
        for hz in (10**6, HZ, 62500000, 999999937, NS):
            for ticks in (1, 2, hz//13, hz - 1, hz):
                ns = (ticks * NS + hz - 1) // hz
                self.assertEqual(lat_ticks(ns, hz), ticks)
            for goal in limits(hz):
                size, count = goal["size"], goal["count"]
                num = size * count * hz
                for delta in range(-12, 13):
                    wall = goal["wall_ticks"] + delta
                    actual = num // (1000 * wall)
                    lo, hi = rate_ticks(size, count, actual, hz)
                    self.assertLessEqual(lo, wall)
                    self.assertGreaterEqual(hi, wall)
                    self.assertEqual((num//(1000*lo), num//(1000*hi)), (actual, actual))
                    self.assertGreater(num//(1000*(lo-1)), actual)
                    self.assertLess(num//(1000*(hi+1)), actual)
            report = audit(simulated(hz))
            self.assertTrue(report["passes_checks"] and report["meets_read_targets_if_confirmed"])
            self.assertIs(report["hardware_verified"], False)
        self.assertIsNone(lat_ticks(1, HZ))
        self.assertIsNone(rate_ticks(4096, 256, 1, HZ))
        self.assertIsNone(rate_ticks(4096, 256, 987654321, 10**6))

    def test_independent_median_constraints(self):
        lines = simulated()
        report = audit(lines)
        self.assertEqual(report["rows"][0]["wall_ticks"], [753436, 753438])
        self.assertEqual(report["rows"][0]["p50_ticks"], 46744)
        # Even 9 requests at the median plus 7 at the wire limit no
        # longer fit this row. The looser rate-only check still permits it.
        too_fast = [s.replace("289.478", "340.000") for s in lines]
        invalid = audit(too_fast)
        self.assertIn("p50_row_time", invalid["rows"][0]["conflicts"])
        self.assertIsNone(invalid["meets_read_targets_if_confirmed"])
        impossible = [s.replace("3595693", "3595694") for s in lines]
        self.assertIn("p50_counter", audit(impossible)["rows"][0]["conflicts"])
        # Three individual medians near three seconds exceed the
        # 12-second budget even when the other three rounds cost nothing.
        slow = [s.replace("289.478", "5.593").replace("215.914", "5.593").replace("21.344", "0.350")
                for s in lines]
        self.assertEqual(audit(slow)["conflicts"], ["rounds_deadline"])

    def test_board_and_timer_are_separate(self):
        lines = simulated()
        ddr52 = [HEADER.replace("H03", "H01").replace("C00300083", "C02200199"), *lines[1:]]
        bad = audit(ddr52)
        self.assertEqual(bad["link"]["bus_ceiling_MB_s"], 104)
        self.assertEqual(bad["link"]["interpreted_timing"], "DDR52")
        self.assertIsNone(bad["link"]["actual_card_hz"])
        self.assertEqual(bad["counter_hz"], HZ)
        self.assertFalse(bad["passes_checks"])
        self.assertEqual([r["conflicts"] for r in bad["rows"]],
                         [["rate_bus", "p50_bus", "p95_bus"]]*2 + [[]])
        self.assertIsNone(bad["meets_read_targets_if_confirmed"])
        for before, after in (("H03", "H02"), ("T57", "T17"), ("P0602", "P0002")):
            with self.subTest(after=after):
                self.assertFalse(audit([HEADER.replace(before, after), *lines[1:]])["passes_checks"])
        hs200 = audit([HEADER.replace("H03", "H02").replace("00300083", "00100083"), *lines[1:]])
        self.assertEqual(hs200["link"]["bus_ceiling_MB_s"], 200)
        self.assertFalse(hs200["link"]["conflicts"])

    def test_incomplete_or_changed_timer(self):
        lines = simulated()
        old = [*lines[:3], lines[3][:-10]]
        with self.assertRaises(ValueError):
            audit(old)
        self.assertEqual(audit(old, HZ)["counter_source"], "supplied for archived P14 transcript")
        with self.assertRaises(ValueError):
            audit(lines, 62500000)
        for suffix in (" F00000000", " F000F423F", " F3B9ACA01", " F00C65D4", " F00C65D400", " FZZZZZZZZ"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                audit([*old[:3], old[3] + suffix])
        for i in range(4):
            bad = list(lines)
            bad[i] = "STOP  TIMED 4K"
            with self.assertRaises(ValueError):
                audit(bad)
        with self.assertRaises(ValueError):
            audit([lines[0], lines[1] + " F00C65D40", *old[2:]], HZ)
        with self.assertRaises(ValueError):
            audit(["A05 EMMC 122142720 58.2 GIB HS400 DMA QD1 T57 V00 S99 X3", *old[1:]], HZ)

    def test_check_against_sampled_glyphs(self):
        font = {c: f"{sum(row << (30-5*i) for i, row in enumerate(mask)):09x}"
                for mask, c in panel_font().items()}
        lines = simulated()
        data = {"lines": lines, "cells": [[font[c] for c in line] for line in lines]}
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "glyphs.json"
            photo.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(read_lines(photo), lines)
            data["lines"][-1] = lines[-1][:-1] + "1"
            photo.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_lines(photo)


if __name__ == "__main__":
    unittest.main()
