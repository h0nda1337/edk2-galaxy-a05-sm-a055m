"""Check P15 hardware evidence and reproduce the separate simulator inputs."""

import json
from collections import Counter
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from audit_emmc_read import audit
from check_msdc_pll import interpret
from check_p15_link import cases, inputs
from check_link_sequence import pll_rates
from compare_emmc_read import compare
from read_emmc_photo import read_lines

DATA = ROOT / "docs/results"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class PhysicalP15(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = load("a05-pll-hardware.json")
        cls.lines = read_lines(DATA / cls.record["panel_observation"])
        cls.result = compare(cls.lines)

    def test_packages_and_return_to_android(self):
        r, build = self.record, load("qemu-storage-pll.json")
        self.assertFalse(build["hardware_test"])
        self.assertEqual(r["release_fd_sha256"], build["firmware_sha256"]["RELEASE"])
        self.assertEqual(r["boot_sha256"], build["diagnostic_boot_sha256"])
        self.assertEqual(r["diagnostic_tar_sha256"], build["diagnostic_tar_sha256"])
        self.assertEqual(r["rollback"]["tar_sha256"], build["rollback_tar_sha256"])
        self.assertEqual(r["rollback"]["boot_sha256"], load("a05-observe-hardware.json")["rollback"]["boot_sha256"])
        self.assertEqual((r["diagnostic"]["bytes"], r["rollback"]["bytes"]), (110592, 32 * 2**20))
        self.assertEqual((r["diagnostic"]["exit_code"], r["rollback"]["exit_code"]), (0, 0))
        post = r["adb_after_rollback"]
        self.assertLess(r["diagnostic"]["utc"], r["rollback"]["utc"])
        self.assertLess(r["rollback"]["utc"], post["utc"])
        self.assertEqual(post["ro.bootimage.build.version.incremental"], r["build"])
        self.assertEqual(post["ro.build.PDA"], r["build"])
        for key in ("sys.boot_completed", "device_provisioned", "user_setup_complete"):
            self.assertEqual(post[key], "1")
        self.assertEqual(post["init.svc.bootanim"], "stopped")
        self.assertFalse(r["installed_partition_read_back"])

    def test_contents_and_clock_evidence(self):
        r, c = self.record, self.result
        d = r["derived_from_control_flow"]
        self.assertEqual(r["physical_runs"], 1)
        self.assertEqual((c["sectors"], c["bytes"]), (r["sector_count"], r["measured_capacity_bytes"]))
        self.assertEqual(c["gpt_header_bytes"], d["gpt_header_size_bytes"])
        self.assertEqual((c["gpt_header_bytes"], c["variant"]), (512, 1))
        self.assertTrue(d["gpt_header_validated"] and d["gpt_array_validated"] and c["factory_crc_checked"])
        self.assertEqual(c["payload_compared_bytes"], d["dma_precheck_bytes"])
        self.assertEqual(c["timed_bytes_compared"], d["verified_timed_bytes"])
        self.assertEqual(c["timed_bytes_compared"], 99 * 2**20)
        self.assertEqual(d["card_write_commands"], 0)
        self.assertIsNone(r["measured_write_metrics"])
        timing = audit(self.lines)
        self.assertTrue(timing["passes_checks"])
        self.assertFalse(timing["hardware_verified"])
        self.assertEqual(timing["link"]["interpreted_timing"], "DDR52")
        self.assertEqual(timing["counter_hz"], 13_000_000)
        self.assertEqual(c["pll_observation"], r["pll_observation"])
        analysis = load("a05-pll-analysis.json")["panel"]
        self.assertEqual(analysis, json.loads(json.dumps(interpret(timing))))
        self.assertIsNone(analysis["selected_hz"])
        self.assertIsNone(analysis["pll"]["measured_hz"])
        self.assertIsNone(r["link_observation"]["actual_card_hz"])
        self.assertIsNone(r["link_observation"]["signal_uv"])

    def test_physical_read_metrics(self):
        r, c = self.record, self.result
        fields = ("pattern", "size", "count", "MB_s", "p50_us", "p95_us", "meets_read_target")
        self.assertEqual((r["profile"], r["method"]), (c["profile"], c["method"]))
        self.assertEqual((c["queue_depth"], c["rounds"]), (1, 3))
        self.assertEqual(r["measured_read_metrics"], [{k: row[k] for k in fields} for row in c["rows"]])
        self.assertEqual([row["MB_s"] for row in c["rows"]], [84.108, 83.268, 27.428])
        self.assertEqual([row["meets_read_target"] for row in c["rows"]], [False, False, True])
        self.assertFalse(c["all_read_targets_met"] or r["all_read_targets_met"])

    def test_replay_only(self):
        builds = load("qemu-link-sim.json")
        results = load("qemu-p15-link.json")
        self.assertEqual([r["build"] for r in results], ["DEBUG_GCC", "RELEASE_GCC"])
        self.assertEqual(inputs(), (0xec4ec, 2, 8))
        self.assertEqual(pll_rates(*inputs()), (191999939, 47999985, 47999985, 2))
        self.assertIsNone(pll_rates(0xec4ec, 2, 12))
        groups = Counter(t[0] for t in cases(inputs()))
        for r in results:
            mode = r["build"].split("_")[0]
            self.assertFalse(r["hardware_test"])
            self.assertEqual(r["fd_sha256"], builds["firmware"][mode])
            self.assertEqual(r["link_sim_obj_sha256"], builds["link_sim_obj_sha256"][mode])
            self.assertEqual((r["pcw"], r["post_code"], r["assumed_entry_divisor"]), inputs())
            self.assertEqual(r["vectors"], sum(groups.values()))
            self.assertEqual(r["groups"], groups)
            self.assertEqual(r["nominal_hz"], dict(entry=47999985, low=47999985, high=191999939))
            self.assertIsNone(r["measured_hz"])
