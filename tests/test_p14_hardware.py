"""Cross-check the single P14 run without publishing photos or device logs."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from a05_gpt_report import identity
from audit_emmc_read import audit
from compare_emmc_read import compare
from read_emmc_photo import read_lines, sampling_spans

DATA = ROOT / "docs/results"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class PhysicalP14(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = load("a05-observe-hardware.json")
        cls.lines = read_lines(DATA / cls.record["panel_observation"])
        cls.result = compare(cls.lines)

    def test_packages_and_return_to_android(self):
        r = self.record
        build = load("qemu-storage-observe.json")
        self.assertFalse(build["hardware_test"])
        self.assertEqual(r["release_fd_sha256"], build["firmware_sha256"]["RELEASE"])
        self.assertEqual(r["boot_sha256"], build["diagnostic_boot_sha256"])
        self.assertEqual(r["diagnostic_tar_sha256"], build["diagnostic_tar_sha256"])
        self.assertEqual(r["rollback"]["tar_sha256"], build["rollback_tar_sha256"])
        self.assertEqual(r["rollback"]["boot_sha256"], load("a05-clock-hardware.json")["rollback"]["boot_sha256"])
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

    def test_one_preparation_and_two_views_of_the_same_result(self):
        r = self.record
        self.assertEqual(r["physical_runs"], 1)
        prep = read_lines(DATA / r["preparation_observation"])
        self.assertEqual(prep[1:], ["CHECK FACTORY SAMPLE"])
        self.assertEqual(prep[0].replace(" V0 PIO", " V1 X3"), self.lines[0])
        self.assertEqual(identity(prep[0])["method"], "PIO")
        with self.assertRaises(ValueError):
            compare(prep)
        for key, widths in [("preparation_observation", [57, 20]),
                            ("panel_observation", [56, 47, 47, 53]),
                            ("same_panel_second_grid", [56, 47, 47, 53])]:
            entry = load(r[key])
            self.assertEqual([sum(s["characters"] for s in sampling_spans(row))
                              for row in entry["grid"]["rows"]], widths)
            if "cells" in entry:
                self.assertEqual(list(map(len, entry["cells"])), widths)
        self.assertNotEqual(load(r["panel_observation"])["grid"], load(r["same_panel_second_grid"])["grid"])

    def test_header_and_link(self):
        r, c = self.record, self.result
        d, link = r["derived_from_control_flow"], r["link_observation"]
        self.assertEqual((c["profile"], c["method"], c["queue_depth"]), (r["profile"], r["method"], 1))
        self.assertEqual((c["sectors"], c["bytes"]), (r["sector_count"], r["measured_capacity_bytes"]))
        self.assertEqual((d["layout_variant"], c["variant"]), (1, 1))
        self.assertEqual(d["gpt_header_identical_copies"], 3)
        self.assertTrue(d["gpt_header_validated"] and d["gpt_array_validated"])
        self.assertEqual(d["gpt_header_size_range_bytes"], [93, 512])
        self.assertIsNone(d["gpt_header_size_bytes"])
        self.assertEqual((d["partition_entry_lba"], d["partition_entry_bytes"]), (2, 128))
        obs = c["link_observation"]
        self.assertEqual([s["input"] for s in obs["selectors"]], link["selected_inputs"])
        for field, key in [("msdc_cfg", "msdc_cfg_initial"), ("top", "top_masked"), ("hs_timing", "hs_timing_byte")]:
            self.assertEqual(obs[field], int(link[key], 16))
        self.assertEqual(obs["gate_status"], link["gates"])
        self.assertEqual(obs["ext_csd_rev"], link["ext_csd_rev"])
        self.assertEqual(obs["generic_cmd6_ms"], link["generic_cmd6_ms"])
        self.assertEqual(int(c["device_type"], 16), int(link["device_type"], 16))
        self.assertTrue(c["hs200_1v8_advertised"] and c["hs400_1v8_advertised"])
        self.assertIsNone(link["actual_card_hz"])
        self.assertIsNone(link["signal_uv"])
        self.assertTrue(d["host_config_and_block_count_restored"])
        self.assertEqual(d["card_write_commands"], 0)
        self.assertIsNone(r["measured_write_metrics"])

    def test_physical_read_metrics(self):
        r, c = self.record, self.result
        timing = audit(self.lines)
        self.assertTrue(timing["passes_checks"])
        self.assertFalse(timing["hardware_verified"])  # Arithmetic never authenticates a photograph.
        self.assertEqual(timing["link"]["interpreted_timing"], r["link_observation"]["inferred_mode"])
        self.assertEqual(timing["link"]["bus_ceiling_MB_s"], 104)
        self.assertEqual((timing["counter_hz"], r["timing_counter_hz"]), (13_000_000, 13_000_000))
        self.assertEqual((c["rounds"], c["queue_depth"]), (r["rounds"], r["queue_depth"]))
        self.assertEqual([row["meets_read_target"] for row in c["rows"]], [False, False, True])
        self.assertFalse(c["all_read_targets_met"] or r["all_read_targets_met"])
        self.assertEqual((c["reference"], c["control_reference"]), (r["goal_reference"], r["control_reference"]))
        self.assertEqual([row["system_control"]["MB_s"] for row in c["rows"]], [112.598, 74.413, 22.048])
        d = r["derived_from_control_flow"]
        self.assertTrue(c["factory_crc_checked"] and d["factory_sample_crc_checked"])
        self.assertEqual(c["payload_compared_bytes"], d["dma_precheck_bytes"])
        self.assertEqual(c["timed_bytes_compared"], d["verified_timed_bytes"])
        self.assertEqual(sum(row["size"] * row["count"] for row in c["rows"]) * c["rounds"], 99 * 2**20)
        fields = ("pattern", "size", "count", "MB_s", "p50_us", "p95_us", "meets_read_target")
        self.assertEqual(r["measured_read_metrics"], [{k: row[k] for k in fields} for row in c["rows"]])
