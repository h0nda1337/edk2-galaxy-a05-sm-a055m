"""The first hardware STOP is evidence of a check, never a benchmark."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from compare_emmc_read import compare, parse_panel
from check_msdc_clock_sources import SOURCE, check_source, decode_stop, stock_file
from read_emmc_photo import decode_cells, panel_font


def load(name):
    return json.loads((ROOT / "docs/results" / (name + ".json")).read_text(encoding="utf-8"))


# Synthetic transcript. No device returned these timings or sector count.
EXAMPLE = ["A05 EMMC 122142720 SECTORS 58.2 GIB HS400 DMA QD1",
           "SEQ 1M 200.0 MB/S  P50 5000 US  P95 5200 US",
           "SEQ 128K 180.0 MB/S  P50 710 US  P95 820 US",
           "RND 4K 20.0 MB/S  P50 185 US  P95 250 US"]


class Panel(unittest.TestCase):
    def test_clock_selectors_from_stock(self):
        report = load("msdc-clock-map")
        source = SOURCE.read_text(encoding="utf-8")
        check_source(report, source)
        for before, after in [("0x94", "0x90"), ("0xC8", "0xC4"), ("0x8783", "0xFFFF"), (">> 9", ">> 8")]:
            with self.assertRaises(ValueError):
                check_source(report, source.replace(before, after))
        with self.assertRaisesRegex(ValueError, "Unexpected vendor module"):
            stock_file(SOURCE.parent, "HostClock.c")
        selectors = report["gates"]
        self.assertEqual([g["id"] for g in selectors], [28, 76])
        for item in selectors:
            self.assertEqual(len(item["parents"]), 1 << item["width"])

    def test_read_clock_snapshot(self):
        report = load("msdc-clock-map")
        # This is the virtual pre-command stop in gated-busy.
        lines = ["A05 EMMC  READ ONLY  CHECKING HOST", "STOP  HOST BUSY",
                 "CFG 00300081  MODE 1 CKPDN 0 RST 0 CKSTB 1", "LAST 00300081 TOP 0602 GATES 01 SET 0 BACK 0"]
        selection = decode_stop(lines, report)
        self.assertEqual([g["input"] for g in selection["selectors"]], ["univpll1_d4", "univpll_d5"])
        self.assertEqual([g["infra_gate_bit"] for g in selection["selectors"]], [0, 1])
        self.assertFalse(selection["output_requested"])
        self.assertFalse(selection["restore_confirmed"])
        for wrong in (lines[:-1], load("a05-emmc-panel")["lines"], EXAMPLE,
                      [*lines[:3], lines[3].replace("0602", "FFFF")],
                      [s.replace("CKSTB 1", "CKSTB 0") for s in lines]):
            with self.assertRaises(ValueError):
                decode_stop(wrong, report)

    def test_hardware_provenance(self):
        trace = load("a05-emmc-hardware")
        model = load("qemu-storage-dma")
        self.assertEqual(trace["release_fd_sha256"], model["firmware_sha256"]["RELEASE"])
        for key in ("diagnostic_tar_sha256", "profile"):
            self.assertEqual(trace[key], model[key])
        self.assertEqual(trace["boot_sha256"], model["diagnostic_boot_sha256"])
        self.assertEqual(trace["rollback"]["tar_sha256"], model["rollback_tar_sha256"])
        self.assertEqual(trace["adb_after_rollback"]["ro.bootimage.build.version.incremental"], trace["build"])
        self.assertIsNone(trace["measured_capacity_bytes"])
        self.assertIsNone(trace["measured_read_metrics"])
        self.assertIsNone(trace["derived_from_control_flow"]["msdc_cfg_value"])
        self.assertEqual(trace["derived_from_control_flow"]["card_commands"], 0)
        panel = load("a05-emmc-panel")
        self.assertEqual([len(row) for row in panel["cells"]], [34, 24])
        self.assertEqual(decode_cells(panel["cells"]), panel["lines"])
        self.assertEqual(panel["lines"], ["A05 EMMC  READ ONLY  CHECKING HOST", "STOP  HOST CLOCK OR MODE"])
        with self.assertRaisesRegex(ValueError, "stopped"):
            compare(panel["lines"])

    def test_ambiguous_text_is_not_guessed(self):
        self.assertEqual(len(panel_font()), 40)
        for masks in ([], ["7ffffffff"], ["800000000"], ["00000000"], ["000000000"] * 59):
            with self.assertRaises(ValueError):
                decode_cells([masks])

    def test_reference_and_units(self):
        result = compare([s.lower() for s in EXAMPLE])
        self.assertIn("unverified", result["source"])
        self.assertEqual(result["bytes"], 122142720 * 512)
        self.assertEqual(result["method"], "DMA")
        self.assertEqual([r["one_ui_MB_s"] for r in result["rows"]], [289.478, 215.914, 21.344])
        self.assertEqual(result["rows"][0]["percent_android_rate"], round(20000 / 289.478, 2))
        self.assertEqual(result["rows"][1]["p50_delta_us"], 111.23)
        self.assertEqual(result["rows"][2]["p95_delta_us"], 18)
        self.assertEqual(parse_panel([EXAMPLE[0].replace("DMA", "PIO"), *EXAMPLE[1:]])["method"], "PIO")

    def test_no_impossible_or_incomplete_comparisons(self):
        for old, new in (("58.2", "58.3"), ("QD1", "QD2"), ("US", "MS"), ("20.0 MB/S", "0.0 MB/S"),
                         ("185 US", "251 US"), ("200.0", "9999.9"), ("RND", "SEQ"),
                         ("SEQ 128K", "STOP"), ("HS400", "UNKNOWN")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                compare([line.replace(old, new) for line in EXAMPLE])
        for rows in (EXAMPLE[:-1], EXAMPLE + EXAMPLE[-1:], [EXAMPLE[0], *reversed(EXAMPLE[1:])]):
            with self.assertRaises(ValueError):
                parse_panel(rows)
