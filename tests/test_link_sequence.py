"""Host checks for the simulated eMMC link and its published coverage."""

from collections import Counter
from itertools import chain
import json
from pathlib import Path
import unittest

import check_link_sequence as sim


class LinkSequenceTest(unittest.TestCase):
    def test_card_order_and_final_state(self):
        for start in (sim.DDR, sim.SDR):
            sequence = list(sim.script(start, 400000000, 3))
            self.assertEqual(sequence[-1][1], sim.TOTAL)
            events = [e for e, _ in sequence]
            settings = [(op, val) for op, val, *_ in events if op in (sim.WIDTH, sim.TIMING)]
            changes = [(sim.TIMING, 2), (sim.TIMING, 1), (sim.WIDTH, 6), (sim.TIMING, 3), (sim.TIMING, 1)]
            changes.insert(0 if start == sim.DDR else len(changes), (sim.WIDTH, 2))
            self.assertEqual(settings, changes)
            self.assertEqual(sum(e[0] == sim.PAGE for e in events), 3)
            self.assertEqual(sum(e[0] == sim.EXT for e in events), 4)
            self.assertEqual([e for e in events if e[0] == sim.HOST][-1][1:3], (start, 50000000))
            self.assertEqual({e[3] for e in events if e[0] in (sim.WIDTH, sim.TIMING)}, {30000})
            self.assertEqual({e[3] for e in events if e[0] not in (sim.WIDTH, sim.TIMING)}, {0})

    def test_entry_clock_is_restored_separately(self):
        rates = sim.pll_rates(0x1713b1, 2, 12)
        self.assertEqual(rates, (149999978, 37499995, 49999993, 4))
        seq = list(sim.script(sim.DDR, 0, 3, rates))
        self.assertEqual(seq[-1][1], (35, 392, 104))
        self.assertEqual([args[:3] for args, _ in seq[3:5]],
                         [(sim.HOST, sim.DDR, 37499995), (sim.STATUS, 0, 0)])
        self.assertEqual([args[:3] for args, _ in seq[-5:]],
                         [(sim.HOST, sim.DDR, 49999993), (sim.STATUS, 0, 0), (sim.EXT, 0, 0),
                          (sim.PAGE, 0, 0), (sim.STATUS, 0, 0)])
        self.assertEqual(sim.pll_rates(0x180000, 2, 12), (156000000, 39000000, 52000000, 4))
        self.assertIsNone(sim.pll_rates(0x180001, 2, 12))  # DDR52 limit
        self.assertIsNone(sim.pll_rates(0x1713b1, 2, 8))
        self.assertIsNone(sim.pll_rates(0xf6276, 2, 12))  # would speed up in DDR
        self.assertIsNone(sim.pll_rates(0x7b13b, 1, 8))   # VCO too low
        self.assertIsNone(sim.pll_rates(0xf6277, 2, 8))
        self.assertEqual(sim.pll_rates(0xf6276, 2, 8), (199999970, 49999993, 49999993, 2))

    def test_physical_bound_and_simulated_paths(self):
        # No phone PCW is assumed. Cross-check the three conditional P14
        # ranges against an independent oracle at and just outside the edges.
        path = Path(__file__).resolve().parents[1] / "docs/results/a05-msdc-pll.json"
        windows = json.loads(path.read_bytes())["panel"]["conditional_pcw"]["inclusive_windows"]
        for w in windows:
            for div, (start, end) in w["hs400_ideal_pcw"].items():
                for pcw in (start-1, start, end, end+1):
                    if not w["pcw"][0] <= pcw <= w["pcw"][1]:
                        continue
                    rates = sim.pll_rates(pcw, w["post_code"], w["ddr_divisor"])
                    self.assertEqual(rates is not None, start <= pcw <= end)
                    if rates:
                        self.assertEqual(rates[-1], int(div))

    def test_coverage_and_failure_policy(self):
        path = Path(__file__).resolve().parents[1] / "docs/results/qemu-link-sim.json"
        report = json.loads(path.read_bytes())
        self.assertIs(report["hardware_test"], False)
        self.assertNotIn(report["profile"], sim.NATIVE_PROFILES)
        self.assertEqual(set(report["firmware"]), {"DEBUG", "RELEASE"})
        self.assertEqual(set(report["link_sim_obj_sha256"]), set(report["firmware"]))
        self.assertEqual(report["link_sim_imports"],
                         ["A05PlanHs400", "A05QualifyHs200", "A05QualifyStrobe", "CompareMem", "CopyMem", "ZeroMem"])
        seen = Counter()
        success = rejected_restored = 0
        for group, request, response in chain(sim.vectors(), sim.pll_vectors()):
            seen[group] += 1
            error, restored, steps, cmd, ds = response[:5]
            if not error:
                success += 1
                self.assertIn(group, ("nominal", "write_only_byte", "pll_nominal"))
                self.assertTrue(restored)
            else:
                self.assertEqual(response[5:], [0]*6)
                if restored:
                    rejected_restored += 1
                    self.assertIn(group, ("page", "missing_byte", "pll_bad_page"))
                    self.assertEqual(error, sim.CORRUPT)
                    extra = 4 if group == "pll_bad_page" and sim.PACKET.unpack(request)[8] == 12 else 0
                    self.assertEqual((steps, cmd, ds), (31 + extra, 392, 104))
                else:
                    fault_at = sim.PACKET.unpack(request)[4]
                    self.assertEqual(steps+cmd+ds, fault_at)
        v = report["vectors_per_binary"]
        self.assertEqual(v["groups"], seen)
        self.assertEqual(seen["timeout"], 2*sum(sim.TOTAL))
        self.assertEqual(seen["failed_return"], 19)
        self.assertEqual(seen["pll_timeout"], 3*sum(sim.TOTAL) + 4)
        self.assertEqual(seen["pll_failed_return"], 26)
        self.assertEqual(seen["pll_state"], 3*(3*31 + 4))
        self.assertEqual(seen["pll_bad_page"], 3)
        self.assertEqual((report["steps"], report["pll_steps"]), (31, 35))
        self.assertEqual(seen["page"], 2*3*report["page_bytes"])
        self.assertEqual(v["cases"], sum(seen.values()))
        self.assertEqual(v["success"], success)
        self.assertEqual(v["rejected"], v["cases"]-success)
        self.assertEqual(v["rejected_after_confirmed_return"], rejected_restored)
        boots = len(report["firmware"])*len(report["trees"])*len(report["levels"])*len(report["shapes"])
        ram = report["ram"]
        self.assertEqual((report["shell_boots"], ram["workload_boots"], ram["control_boots"]), (boots,)*3)
        self.assertEqual(report["total_diskless_boots"], 3*boots)
        self.assertTrue(ram["maps_equal_to_control"])
        self.assertEqual((ram["verified_bytes_per_workload"], ram["window_crc32"]), (99*2**20, "7DC8F87F"))


if __name__ == "__main__":
    unittest.main()
