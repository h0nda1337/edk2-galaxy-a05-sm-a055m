"""Host checks for the simulated eMMC link and its published coverage."""

from collections import Counter
import json
from pathlib import Path
import struct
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
        for group, request, response in sim.vectors():
            seen[group] += 1
            error, restored, steps, cmd, ds = response[:5]
            if not error:
                success += 1
                self.assertIn(group, ("nominal", "write_only_byte"))
                self.assertTrue(restored)
            else:
                self.assertEqual(response[5:], [0]*6)
                if restored:
                    rejected_restored += 1
                    self.assertIn(group, ("page", "missing_byte"))
                    self.assertEqual(error, sim.CORRUPT)
                    self.assertEqual((steps, cmd, ds), sim.TOTAL)
                else:
                    fault_at = struct.unpack("<6I", request)[4]
                    self.assertEqual(steps+cmd+ds, fault_at)
        v = report["vectors_per_binary"]
        self.assertEqual(v["groups"], seen)
        self.assertEqual(seen["timeout"], 2*sum(sim.TOTAL))
        self.assertEqual(seen["failed_return"], 19)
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
