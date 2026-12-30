"""The first hardware STOP is evidence of a check, never a benchmark."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from compare_emmc_read import compare, parse_panel
from a05_gpt_report import decode as decode_gpt
from check_msdc_clock_sources import SOURCE, check_source, decode_stop, stock_file
from read_emmc_photo import decode_cells, panel_font, sampling_spans


def load(name):
    return json.loads((ROOT / "docs/results" / (name + ".json")).read_text(encoding="utf-8"))


# Synthetic timings and HS400. Only the sector count matches the second photo.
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

    def test_clock_hardware_reads_only_lba_one(self):
        trace = load("a05-clock-hardware")
        model = load("qemu-storage-clock")
        self.assertEqual(trace["release_fd_sha256"], model["firmware_sha256"]["RELEASE"])
        self.assertEqual(trace["boot_sha256"], model["diagnostic_boot_sha256"])
        self.assertEqual(trace["diagnostic_tar_sha256"], model["diagnostic_tar_sha256"])
        self.assertEqual(trace["rollback"]["tar_sha256"], model["rollback_tar_sha256"])
        self.assertEqual(trace["adb_after_rollback"]["ro.bootimage.build.version.incremental"], trace["build"])
        panel = load("a05-clock-panel")
        self.assertEqual([sum(span["characters"] for span in sampling_spans(r))
                          for r in panel["grid"]["rows"]], list(map(len, panel["cells"])))
        self.assertEqual([len(row) for row in panel["cells"]], [46, 16, 42, 43])
        lines = decode_cells(panel["cells"])
        self.assertEqual(lines, panel["lines"])
        info = trace["derived_from_control_flow"]
        count = trace["sector_count"]
        self.assertEqual(count * trace["sector_size_bytes"], 62_537_072_640)
        self.assertEqual(trace["measured_capacity_bytes"], count * 512)
        self.assertEqual(lines[0], f"A05 EMMC {count} SECTORS {count / 2**21:.1f} GIB HS PIO QD1")
        self.assertEqual(lines[1], "STOP  GPT LAYOUT")
        cfg = int(info["msdc_cfg_initial"], 16)
        self.assertEqual(lines[2], f"CFG {cfg:08X}  MODE 1 CKPDN 0 RST 0 CKSTB 1")
        self.assertEqual(cfg & 0x87, 0x81)
        self.assertEqual(lines[3], "CMD17 EVT 00001100 R1 00000900 SET 1 BACK 1")
        self.assertEqual(info["card_commands"], [{"cmd": 8, "kind": "EXT_CSD"}, {"cmd": 17, "lba": 1, "blocks": 1}])
        self.assertTrue(info["clock_output_requested"] and info["host_config_and_block_count_restored"])
        self.assertFalse(any(info[k] for k in ("gpt_header_validated", "gpt_array_read", "super_read",
                                              "dma_started", "card_write_commands")))
        self.assertIsNone(trace["measured_read_metrics"])
        with self.assertRaisesRegex(ValueError, "stopped"):
            compare(lines)
        with self.assertRaises(ValueError):
            decode_stop(lines, load("msdc-clock-map"))

    def test_grid_limits(self):
        for row in ([], [{"characters": 1}] * 3, [{"characters": 57}, {"characters": 2}],
                    {"characters": 0}, {"characters": True}):
            with self.assertRaises(ValueError):
                sampling_spans(row)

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

    def test_three_round_reader_requires_rate_and_both_latencies(self):
        # Synthetic boundary values. This does not assert physical results.
        lines = ["A05 EMMC 122142720 58.2 GIB HS400 DMA QD1 T57 V01 X3",
                 "SEQ 1M 289.478 MB/S P50 3595769 P95 3851077 NS",
                 "SEQ 128K 215.914 MB/S P50 598770 P95 654538 NS",
                 "RND 4K 21.344 MB/S P50 175154 P95 232000 NS"]
        report = compare(lines)
        self.assertTrue(report["all_read_targets_met"])
        for tag, verified, matched in (("", None, False), (" C33", 33 * 2**20, False),
                                       (" F33", 33 * 2**20, True), (" S99", 33 * 2**20, True)):
            tagged = compare([lines[0].replace(" X3", tag + " X3"), *lines[1:]])
            self.assertEqual(tagged["payload_compared_bytes"], verified)
            self.assertEqual(tagged["factory_crc_checked"], matched)
            self.assertEqual(tagged["source"], "transcript, unverified origin")
            self.assertEqual(tagged.get("paired_system", False), tag == " S99")
            self.assertEqual(tagged.get("timed_bytes_compared"), 99 * 2**20 if tag == " S99" else None)
            self.assertEqual(tagged["all_read_targets_met"], report["all_read_targets_met"])
            if tag == " S99":
                self.assertEqual(tagged["window_first_lba_factory"], 7563264)
                self.assertEqual([r["system_control"]["MB_s"] for r in tagged["rows"]], [112.598, 74.413, 22.048])
                self.assertEqual([r["one_ui_MB_s"] for r in tagged["rows"]], [289.478, 215.914, 21.344])
                rnd = tagged["rows"][2]["system_control"]
                self.assertEqual((rnd["p50_delta_us"], rnd["p95_delta_us"]), (-8.153, -23.077))
                self.assertLess(rnd["percent_of_control_rate"], 100)
                for i in range(1, 4):
                    with self.assertRaises(ValueError):
                        compare([lines[0].replace(" X3", tag + " X3"), *lines[1:i], "STOP  TIMED 4K", *lines[i+1:]])
            else:
                self.assertFalse(any("system_control" in r for r in tagged["rows"]))
        for tag in (" F32", " F33 C33", " C33 F33", " F33 F33", " X33", " S33", " F99", " F33 S99", " S99 S99"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                compare([lines[0].replace(" X3", tag + " X3"), *lines[1:]])
        self.assertTrue(report["hs400_advertised"] and report["hs200_advertised"])
        self.assertTrue(report["hs200_1v8_advertised"] and report["hs400_1v8_advertised"])
        other_voltage = compare([s.replace("T57", "TA3") for s in lines])
        self.assertTrue(other_voltage["hs200_advertised"] and other_voltage["hs400_advertised"])
        self.assertFalse(other_voltage["hs200_1v8_advertised"] or other_voltage["hs400_1v8_advertised"])
        self.assertEqual((report["rounds"], report["variant"]), (3, 1))
        self.assertEqual(report["rows"][2]["p95_delta_us"], 0)
        for old, new in (("289.478", "289.477"), ("598770", "598771"), ("232000", "232001")):
            report = compare([s.replace(old, new) for s in lines])
            self.assertFalse(report["all_read_targets_met"])
            self.assertEqual(sum(row["meets_read_target"] for row in report["rows"]), 2)
        for old, new in (("DMA", "PIO"), ("X3", "X2"), ("T57", "TZZ"), ("V01", "V08"),
                         ("P50 175154", "P50 232001"), (" NS", " US"), ("289.478", "99999.999")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                compare([s.replace(old, new) for s in lines])

    def test_gpt_stop_transcript(self):
        lines = ["A05 EMMC 122142720 58.2 GIB HS PIO QD1 T57 V00",
                 "STOP  GPT HEADER F0010 I0 SET 1 BACK 1",
                 f"REV 00010000 SIZE 0000005C MY 00000001 ALT {122142718:08X}",
                 f"U 00000022 {122142720 - 34:08X} A 00000002 N 00000080 E 00000080"]
        stop = decode_gpt(lines)
        self.assertEqual(stop["conditions"], ["alternate_lba"])
        self.assertTrue(stop["header_crc_reported"] and stop["host_restored"])
        self.assertIsNone(stop["read_metrics"])
        with self.assertRaises(ValueError):
            compare(lines)
        for old, new in (("F0010", "F0000"), ("F0010", "F0090"), ("I0", "I2"),
                         ("F0010", "F1010"), ("F0010", "F2000"), ("F0010", "F2410"),
                         ("SIZE 0000005C", "SIZE 00000000"), ("PIO", "DMA"), ("58.2", "58.3")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                decode_gpt([s.replace(old, new) for s in lines])

    def test_no_impossible_or_incomplete_comparisons(self):
        for old, new in (("58.2", "58.3"), ("QD1", "QD2"), ("US", "MS"), ("20.0 MB/S", "0.0 MB/S"),
                         ("185 US", "251 US"), ("200.0", "9999.9"), ("RND", "SEQ"),
                         ("SEQ 128K", "STOP"), ("HS400", "UNKNOWN")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                compare([line.replace(old, new) for line in EXAMPLE])
        for rows in (EXAMPLE[:-1], EXAMPLE + EXAMPLE[-1:], [EXAMPLE[0], *reversed(EXAMPLE[1:])]):
            with self.assertRaises(ValueError):
                parse_panel(rows)
