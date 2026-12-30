"""Check the published diskless workload and the delayed completion controls."""

import json
from pathlib import Path
import unittest

from check_phone_storage import PAIR_QUARANTINE, PAIR_STOP, SYSTEM_SHA256, matrix
from compare_dma_schedule import DELAYS, PROFILES
from inspect_fd import EMMC_OVERLAP
from package_boot_v4 import NATIVE_PROFILES


def read(name):
    path = Path(__file__).resolve().parents[1] / "docs/results" / (name + ".json")
    return json.loads(path.read_bytes())


class ScheduleTest(unittest.TestCase):
    def test_qemu_only_profile_has_its_own_driver_and_cannot_be_packaged(self):
        data = read("qemu-overlap")
        code = read("qemu-overlap-code")
        self.assertNotIn(data["profile"], NATIVE_PROFILES)
        self.assertEqual(data["profile"], code["profile"])
        self.assertEqual(code["fd_sha256"], data["firmware_sha256"]["RELEASE"])
        self.assertEqual(list(code["text_sections"]), ["A05Sec", *EMMC_OVERLAP])
        self.assertTrue(data["packaging_rejected"])
        self.assertIs(data["hardware_test"], False)
        self.assertEqual(data["factory_snapshot_sha256"], SYSTEM_SHA256)
        self.assertEqual(data["compared_bytes_per_timed_run"], 99 * 2**20)
        self.assertEqual(data["timer_replays"], 24)
        self.assertEqual(data["nominal_per_run"], read("qemu-storage-system")["nominal_per_run"])

    def test_failures_in_the_two_halves(self):
        data = read("qemu-overlap")
        passed, stopped, reject = matrix("qemu-overlap")
        self.assertEqual(len(set((*passed, *stopped, *reject))), len(passed) + len(stopped) + len(reject))
        self.assertEqual(set(stopped) - set(matrix("emmc-system")[1]), set(PAIR_STOP))
        self.assertEqual(data["outcomes"], dict(read=8*len(passed), stop=8*len(stopped), reject=8*len(reject)))
        self.assertEqual(data["runs_verified"], sum(data["outcomes"].values()))
        self.assertEqual(data["quarantine"], sorted(PAIR_QUARANTINE))
        self.assertEqual(set(data["paired_faults"]), set(PAIR_STOP))
        for name, (reason, count) in PAIR_STOP.items():
            self.assertEqual(stopped[name], reason)
            row = data["paired_faults"][name]
            self.assertEqual(row["result"], "stop")
            self.assertEqual(row["window_requests"], count + 385 + int(name == "paired-command"))
            self.assertEqual((row["dma_starts"], row["dma_stops"]), (count, count))
            self.assertEqual(row["blocks_after"], PAIR_QUARANTINE.get(name, 7))

    def test_cache_coverage_is_conserved(self):
        data = read("qemu-overlap")
        self.assertEqual(data["cache_runs"], 32)
        old, new = [data["cache_trace"][p] for p in PROFILES]
        for key in ("ivac_lines", "line_bytes", "payload_ivac_lines", "civac_lines"):
            self.assertEqual(old[key], new[key])
        self.assertEqual(new["payload_ivac_lines"], (132 * 2**20 + 4 * 4096) // 64)
        for key in ("payload_ranges", "ranges_ending_in_dsb_sy"):
            self.assertEqual(new[key] - old[key], 48 * 2)

    def test_response_sweep(self):
        report = read("qemu-dma-intervals")
        self.assertIs(report["hardware_test"], False)
        self.assertEqual(report["factory_snapshot_sha256"], SYSTEM_SHA256)
        self.assertEqual(report["profiles"]["qemu-overlap"], read("qemu-overlap")["firmware_sha256"]["RELEASE"])
        self.assertEqual(report["profiles"]["emmc-system"], read("qemu-storage-system")["firmware_sha256"]["RELEASE"])
        self.assertEqual([r["interval"] for r in report["rows"]], list(DELAYS))
        self.assertEqual(report["runs_verified"], 8*len(DELAYS))
        for row in report["rows"]:
            a, b = (row[k] for k in PROFILES)
            for left, right in zip(a["work"], b["work"], strict=True):
                self.assertEqual(left["size"], right["size"])
                for p in ("p50", "p95"):
                    self.assertLess(right[p], left[p])
            for name in PROFILES:
                self.assertEqual(row[name]["work"][1:], report["rows"][0][name]["work"][1:])
            if not row["interval"]:
                self.assertIsNone(a["completion"])
                self.assertIsNone(b["completion"])
                continue
            for arm in (a, b):
                self.assertEqual(arm["completion"]["pairs"], 48)
                self.assertEqual(arm["completion"]["interval"], row["interval"])
            self.assertLess(a["completion"]["second_poll_max"], b["completion"]["second_poll_min"])
            self.assertLess(b["completion"]["polls"], a["completion"]["polls"])


if __name__ == "__main__":
    unittest.main()
