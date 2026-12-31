"""Cross-check the P15 instrument on synthetic fields, without any device."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_phone_storage as lab
import check_pit_layout as pit
import observe_fixture as obs
from a05_gpt_report import decode
from audit_emmc_read import audit
from check_msdc_pll import ddr_bounds, interpret, settings, source_windows
from compare_emmc_read import compare
from inspect_fd import EMMC_OBSERVE, EMMC_PLL
from package_boot_v4 import NATIVE_PROFILES


def load(name):
    return json.loads((ROOT / "docs/results" / (name + ".json")).read_bytes())


def example():
    # Reuse the four fixed timing rows as test input, adding fabricated fields.
    # There is no physical P15 capture in this fixture.
    lines = load("a05-observe-panel")["lines"]
    lines[0] = lines[0].replace("P14", "P15")
    lines[1] += " K020F6276"
    lines[2] += " D3 Z512"
    return lines


class Pll(unittest.TestCase):
    def test_both_paths_are_conditional(self):
        data = interpret(audit(example()))
        self.assertIsNone(data["selected_hz"])
        self.assertIsNone(data["pll"]["measured_hz"])
        self.assertEqual(data["gpt_header_bytes"], 512)
        self.assertEqual(data["pll"]["same_register"]["nominal_hz"], 399999939)
        self.assertEqual(data["pll"]["vendor_descriptor"]["nominal_hz"], 199999970)
        self.assertFalse(data["pll"]["same_divider"])
        for key, ddr, hs in (("same_register", [8], [2]), ("vendor_descriptor", [], [])):
            self.assertEqual(data["conditional_paths"][key],
                             dict(ddr52_compatible_source_divisors=ddr, hs400_ideal_divisors=hs))
        self.assertTrue(settings(0x020f6276, 2)["same_divider"])
        self.assertFalse(settings(1, 7)["vco_in_descriptor_range"])
        # A single PCW step straddles the 400 MHz source limit. The rate
        # displayed by a clock API must not turn a higher setting into 400.
        high = [s.replace("F6276", "F6277") for s in example()]
        self.assertEqual(interpret(audit(high))["conditional_paths"]["same_register"]["hs400_ideal_divisors"], [])

    def test_bound_uses_the_physical_panel_only(self):
        old = load("a05-observe-panel")["lines"]
        data = load("a05-msdc-pll")
        self.assertEqual(data["panel"], interpret(audit(old)))
        self.assertIsNone(data["panel"]["pll"])
        baseline = ddr_bounds(audit(old))
        self.assertEqual(baseline["minimum_integer_card_hz"], 42174024)
        self.assertEqual(baseline["limiting_metric"]["ticks"], 161609)
        self.assertEqual(baseline["conditional_constant_source_hz"],
                         {"8": [337392192, 416000000], "12": [506088287, 624000000]})
        self.assertEqual(data["board"]["dtb_sha256"], load("a05-hs400-board")["dtb_sha256"])
        self.assertEqual(data["board"]["pcw_field"]["address"], "0x1000c340")
        self.assertEqual(data["board"]["descriptor_divider"]["address"], "0x1000c320")
        invalid = audit(old)
        invalid["link"]["ckdiv"] = 0
        with self.assertRaises(ValueError):
            ddr_bounds(invalid)

    def test_pcw_windows(self):
        data = interpret(audit(load("a05-observe-panel")["lines"]))
        windows = data["conditional_pcw"]
        self.assertFalse(windows["distinct_post_codes_can_both_fit"])
        self.assertNotIn("compatible_fields", windows)
        expected = [(2, 8, 0x0e6c4f, 0x100000, 2, 0x0e6c4f, 0x0f6276),
                    (2, 12, 0x137706, 0x180000, 4, 0x166e8e, 0x180000),
                    (3, 8, 0x19f408, 0x200000, 2, 0x19f408, 0x1ec4ec)]
        self.assertEqual(windows["inclusive_windows"],
                         [dict(post_code=code, ddr_divisor=slow, pcw=[a, b], hs400_ideal_pcw={str(fast): [x, y]})
                          for code, slow, a, b, fast, x, y in expected])
        # Test both sides of every boundary directly in cycles per block.
        edges = {e + delta for _, _, a, b, _, x, y in expected
                 for e in (a, b, x, y) for delta in (-1, 0, 1)}
        for pcw in sorted(edges):
            vco = pcw * 26_000_000
            for post in range(8):
                den = 16384 << post
                for div in (8, 12):
                    fit = (1_500_000_000 * 16384 <= vco <= 3_800_000_000 * 16384 and
                           vco <= 52_000_000 * den * div and
                           2 * vco * 161610 >= 1048576 * 13_000_000 * den * div)
                    hits = [w for w in windows["inclusive_windows"] if w["post_code"] == post
                            and w["ddr_divisor"] == div and w["pcw"][0] <= pcw <= w["pcw"][1]]
                    self.assertEqual(len(hits), int(fit))
                    for hit in hits:
                        for fast in (2, 4):
                            first, last = hit["hs400_ideal_pcw"].get(str(fast), (1, 0))
                            self.assertEqual(first <= pcw <= last,
                                             145_807_000 * den * fast <= vco <= 200_000_000 * den * fast)
        # Lower throughput on a different panel could leave both options open.
        relaxed = dict(data["conditional_ddr52"], payload_lower_bound_hz=[26_000_000, 1])
        self.assertTrue(source_windows(relaxed, load("a05-hs400-board")["wire_limits"])
                        ["distinct_post_codes_can_both_fit"])

    def test_compatible_does_not_select_a_source(self):
        for local, vendor, pcw, expected in ((2, 3, 0x0f6276, ["same_register"]),
                                              (3, 2, 0x0f6276, ["vendor_descriptor"]),
                                              (2, 2, 0x137706, ["same_register", "vendor_descriptor"]),
                                              (1, 3, 0x0f6276, []),
                                              (1, 3, 0x07b13b, [])):
            rows = [s.replace("K020F6276", f"K{local:02X}{pcw:06X}").replace(" D3", f" D{vendor}")
                    for s in example()]
            data = interpret(audit(rows))
            self.assertEqual(data["conditional_pcw"]["compatible_fields"], expected)
            self.assertIsNone(data["selected_hz"])

    def test_valid_sizes_and_counter(self):
        for size in (92, 93, 96, 512):
            rows = [r.replace("Z512", f"Z{size}").replace("V1", "V0" if size == 92 else "V1")
                    for r in example()]
            self.assertEqual(compare(rows)["gpt_header_bytes"], size)
            self.assertEqual(audit(rows)["counter_source"], "P15 transcript")
            self.assertEqual(audit(rows)["counter_hz"], 13000000)
        old = compare(load("a05-observe-panel")["lines"])
        self.assertEqual(compare(example())["rows"], old["rows"])

    def test_contradictory_or_truncated_fields(self):
        for a, b in (("P0101", "P0102"), ("G0", "G1"), ("P15", "P14"),
                     ("V1", "V0"), ("Z512", "Z92"), ("Z512", "Z091"), ("Z512", "Z513"),
                     (" F00C65D40", ""), ("F00C65D40", "F00000005"), ("K020F6276", "K020F627"),
                     ("K020F6276", "K820F6276"), ("K020F6276", "K02400000"),
                     ("K020F6276", "K02000000"), ("K020F6276", "K023FFFFF"),
                     (" D3", ""), ("D3", "D8"), (" Z512", ""), (" K020F6276", ""),
                     ("84.108", "00084.108")):
            with self.subTest(field=(a, b)), self.assertRaises(ValueError):
                compare([r.replace(a, b) for r in example()])

    def test_pll_stops_discard_all_rows(self):
        cfg = "CFG 02200199 MODE 1 CKPDN 0 RST 0 CKSTB 1"
        for case, reason in obs.PLL_STOP.items():
            early = case in obs.PLL_FIRST + obs.PLL_PATH
            header = obs.header(case, 0x02200199, case in obs.PLL_AFTER, True, True)
            cmd = 8 if early else 18
            lines = [header, "STOP " + reason, cfg, f"CMD{cmd} EVT 00001100 R1 00000900 SET 1 BACK 1"]
            r = decode(lines)
            self.assertEqual((r["command"], r["stop"], r["read_metrics"]), (cmd, reason, None))
            self.assertTrue(r["host_restored"])
            with self.assertRaises(ValueError):
                compare(lines)
            with self.assertRaises(ValueError):
                decode([x.replace(f"CMD{cmd} ", "CMD17 ") for x in lines])
            with self.assertRaises(ValueError):
                decode([x.replace("A05P15", "A05P14") for x in lines])
            with self.assertRaises(ValueError):
                decode([header, "STOP PLL INVALID" if reason == "PLL SOURCE" else "STOP PLL SOURCE",
                        *lines[2:]])

    def test_profile_and_fault_isolation(self):
        self.assertIn("emmc-pll", NATIVE_PROFILES)
        self.assertNotIn("qemu-overlap", NATIVE_PROFILES)
        self.assertEqual(set(EMMC_PLL) - set(EMMC_OBSERVE), {"A05EmmcPllDxe"})
        self.assertEqual(set(EMMC_OBSERVE) - set(EMMC_PLL), {"A05EmmcObserveDxe"})
        old = lab.matrix("emmc-observe")
        new = lab.matrix("emmc-pll")
        for a, b, extra in zip(old, new, (obs.PLL_PASS, obs.PLL_STOP, obs.PLL_DT), strict=True):
            self.assertEqual(set(b) - set(a), set(extra))
            self.assertTrue(set(a) < set(b))
        cases = [case for group in new for case in group]
        self.assertEqual(len(cases), len(set(cases)))

    def test_matrix_and_cache(self):
        r = load("qemu-storage-pll")
        self.assertFalse(r["hardware_test"])
        self.assertEqual(r["firmware_sha256"]["RELEASE"], load("emmc-pll-code")["fd_sha256"])
        previous = load("qemu-storage-observe")
        for k in ("cache_trace", "rollback_tar_sha256", "dtb_sha256", "timed_bytes_compared",
                  "window_first_lba_factory", "factory_snapshot_sha256", "cache_guest_counter_hz"):
            self.assertEqual(r[k], previous[k])
        self.assertEqual(r["cache_runs"], 12)
        passed, stopped, rejected = lab.matrix("emmc-pll")
        self.assertEqual(r["runs_verified"], 12*(len(passed)+len(stopped)+len(rejected)))
        self.assertEqual(r["outcomes"], dict(read=12*len(passed), stop=12*len(stopped), reject=12*len(rejected)))
        self.assertEqual(r["nominal_per_run"]["pll_reads"], 6)
        self.assertEqual(set(r["pll_faults"]), set(obs.PLL_STOP))
        for cases, samples, reads, dma in ((obs.PLL_PATH, 0, 0, 0), (obs.PLL_FIRST, 2, 0, 0),
                                           (obs.PLL_BEFORE, 4, 391, 0), (obs.PLL_AFTER, 6, 2059, 1668)):
            for case in cases:
                item = r["pll_faults"][case]
                self.assertEqual((item["pll_reads"], item["reads"], item["dma_starts"], item["dma_stops"]),
                                 (samples, reads, dma, dma))
                self.assertEqual(item["result"], "stop")

    def test_detailed_layout_and_replay(self):
        report = load("qemu-pit-layout-pll")
        self.assertFalse(report["hardware_test"])
        self.assertTrue(report["synthetic"])
        profile = report["profiles"]["emmc-pll"]
        self.assertEqual(profile["runs_verified"], 4*len(pit.CASES))
        self.assertEqual(profile["outcomes"], load("qemu-pit-layout")["profiles"]["emmc-observe"]["outcomes"])
        for name, size in (("ok", 92), ("header96", 96), ("header512", 512)):
            self.assertEqual(profile["layouts"][name], dict(read=True, dma_starts=1668, header_bytes=size, pll_reads=6))
        timing = load("qemu-read-replay-pll")
        self.assertEqual(timing["sources"], load("qemu-read-replay")["sources"])
        self.assertEqual(timing["firmware_sha256"], profile["firmware_sha256"])
        self.assertFalse(timing["hardware_test"])
        self.assertEqual(timing["device_commands"], 0)


if __name__ == "__main__":
    unittest.main()
