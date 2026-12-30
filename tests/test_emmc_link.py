"""Offline timing constraints for QD1 on the A05's 8-bit data bus."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_emmc_link import bounds, check_controller, read_report, report


class LinkTest(unittest.TestCase):
    def test_only_the_samsung_layout_can_explain_the_saved_observation(self):
        saved = read_report("a05-emmc-link")
        self.assertEqual(report(saved["board"]), saved)
        initial = saved["inherited"]
        self.assertEqual((initial["mode"], initial["ckmod"], initial["ckdiv"]), (1, 2, 1))
        self.assertEqual(initial["inferred_mode"], "DDR52")
        for field in ("actual_hz", "measured_MB_s", "card_device_type"):
            self.assertIsNone(initial[field])
        for key, value in (("bus_bits", 4), ("maximum_hz", 52000000), ("divider_bits", 8),
                           ("modes_1v8", ["HS400"]), ("build", "other")):
            with self.subTest(field=key), self.assertRaises(ValueError):
                report(dict(saved["board"], **{key: value}))
        with self.assertRaises(ValueError):
            check_controller(Path(__file__), Path(__file__).parent)

    def test_each_threshold_constrains_the_bus(self):
        saved = read_report("a05-emmc-link")
        rows = saved["rows"]
        self.assertEqual([r["required_MB_s_rounded_up"] for r in rows],
                         [291.614, 218.903, 23.386, 224.913, 212.329, 35.882])
        self.assertEqual([r["limits"]["HS400"]["payload_min_ns"] for r in rows],
                         [2621440, 327680, 10240] * 2)
        self.assertEqual(rows[0]["hs400_remaining_ns"],
                         {"mean_from_rate": 1000859, "p50": 974329, "p95": 1229637})
        self.assertEqual(rows[4]["limits"]["HS200"]["excluded_by"], ["p50"])
        for r in rows:
            self.assertEqual(r["limits"]["HS400"]["excluded_by"], [])
            for mode in ("HS200", "DDR52"):
                self.assertEqual(bool(r["limits"][mode]["excluded_by"]), r["size"] != 4096)

    def test_equality_and_rounding(self):
        args = dict(size=4096, p50_ns=20480, p95_ns=20480, MB_s=200)
        for changes, reasons in [({}, []), ({"MB_s": 200.001}, ["rate"]),
                                 ({"p50_ns": 20479}, ["p50"]),
                                 ({"p50_ns": 20479, "p95_ns": 20479}, ["p50", "p95"])]:
            result = bounds("read", {**args, **changes})
            self.assertEqual(result["limits"]["HS200"]["excluded_by"], reasons)
        self.assertEqual(bounds("write", args)["limits"]["DDR52"]["payload_min_ns"], 39385)
        for changes in ({"size": 0}, {"p50_ns": 0}, {"p95_ns": 20000}, {"MB_s": 0}):
            with self.assertRaises(ValueError):
                bounds("write", {**args, **changes})
