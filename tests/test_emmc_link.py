"""Offline timing constraints for QD1 on the A05's 8-bit data bus."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_emmc_link import bounds, check_controller, read_report, report
from check_hs400_board import clock_budget, pad_fields


class LinkTest(unittest.TestCase):
    def test_joint_delay_banks(self):
        data = read_report("a05-hs200-board")
        self.assertIs(data["hardware_test"], False)
        self.assertEqual(data["dtb_sha256"], read_report("a05-emmc-link")["board"]["dtb_sha256"])
        self.assertEqual([(scan["first"], scan["last"]) for scan in data["joint_scans"]], [(0, 63)] * 2)
        for name, shift in (("top_cmd", 0), ("top_control", 2)):
            fields = data[name]
            self.assertEqual(fields["secondary_shift"], shift)
            self.assertEqual(fields["primary_shift"], 5 + shift)
            self.assertEqual(fields["secondary_enable_bit"], 10 + shift)
            self.assertEqual(fields["primary_enable_bit"], 11 + shift)
            self.assertEqual(fields["field_bits"], 5)
            self.assertEqual(int(fields["field_mask"], 16), 4095 << shift)

    def test_diskless_hs200_report(self):
        from hs200_vectors import PATTERN_SHA256, oracle, vectors

        saved = read_report("qemu-hs200")
        self.assertIs(saved["hardware_test"], False)
        self.assertEqual(saved["profile"], "qemu-shell")
        self.assertEqual(saved["strobe_vectors_per_binary"],
                         read_report("qemu-strobe")["vectors_per_binary"]["cases"])
        runs = saved["shell_cases_per_binary_per_tree"]
        self.assertEqual(len(saved["firmware"]) * len(saved["trees"]) * len(runs),
                         saved["total_diskless_boots"])
        self.assertTrue(all(r["disks"] == 0 and (r["cmd21_edge"], r["cmd21_tap"]) == (1, 44)
                            for r in runs))
        stats = saved["cmd21_vectors_per_binary"]
        self.assertEqual(stats["pattern_sha256"], PATTERN_SHA256)
        accepted = 0
        groups = {}
        for group, probe in vectors():
            accepted += oracle(probe)[0] == 0
            groups[group] = groups.get(group, 0) + 1
        self.assertEqual(groups, stats["groups"])
        self.assertEqual(accepted, stats["passed"])
        self.assertEqual(sum(groups.values()), stats["cases"])
        self.assertEqual(stats["cases"] - accepted, stats["rejected"])

    def test_hs400_static_inputs_are_not_live_measurements(self):
        board = read_report("a05-hs400-board")
        self.assertEqual(board["dtb_sha256"], read_report("a05-emmc-link")["board"]["dtb_sha256"])
        self.assertEqual(clock_budget(), board["wire_limits"])
        self.assertEqual(clock_budget()["source_hz_if_div2"], [291614000, 400000000])
        self.assertEqual(clock_budget()["source_hz_if_div4"], [583228000, 800000000])
        self.assertEqual(board["initial_top_ds"], pad_fields(0x12814))
        self.assertEqual((board["initial_top_ds"]["dly1"], board["initial_top_ds"]["dly3"]), (10, 20))
        self.assertEqual([p["denominator"] for p in board["source_choices"]], [1, 1, 6, 14, 8, 4, 10, 16])
        self.assertEqual([p["name"] for p in board["source_choices"]],
                         read_report("msdc-clock-map")["gates"][1]["parents"])
        self.assertEqual(board["call_sites"]["msdc_execute_hs400_tuning"], "mmc_get_ext_csd")
        self.assertEqual(board["default_and_uhs_pinmux"]["pins_ds"], [0x8301])
        self.assertEqual(board["req_vcore_property"], 700000)
        self.assertEqual(board["vmmc_constraint_uv"], [2900000, 3300000])
        self.assertNotIn("actual_hz", board)
        for raw in (-1, 0x8000, 0x20, 0x20000):
            with self.assertRaises(ValueError):
                pad_fields(raw)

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
