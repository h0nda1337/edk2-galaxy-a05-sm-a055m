"""P17 must separate a valid read from a strict cross-copy match."""

import json
from copy import deepcopy
from pathlib import Path
import struct
import sys
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_phone_storage as lab
import tail_fixture as fx
from check_emmc_tail import parse
from inspect_fd import EMMC_TAIL, EMMC_REOPEN
from package_boot_v4 import NATIVE_PROFILES
from summarize_tail import check


def report(key):
    return json.loads((ROOT / "docs/results" / (key + ".json")).read_bytes())


class Tail(unittest.TestCase):
    def test_unique_profile(self):
        self.assertIn("emmc-tail", NATIVE_PROFILES)
        self.assertNotIn(EMMC_TAIL["A05EmmcTailDxe"], EMMC_REOPEN.values())
        self.assertNotIn("A05EmmcReopenDxe", EMMC_TAIL)
        groups = lab.matrix("emmc-tail")
        cases = [s for group in groups for s in group]
        self.assertEqual(len(cases), len(set(cases)))
        self.assertEqual(set(cases), set(fx.PASS) | set(fx.STOP) | set(fx.EARLY) | set(groups[2]))

    def test_sector_rounding_and_declared_crc(self):
        for case in ("ok", "t17-packed", "t17-pad", "t17-short", "t17-padding", "t17-add", "compact"):
            d = fx.medium(lab.make_table("ok"), case)
            self.assertEqual(len(d), 69*512)
            for h, expected, loc in [(d[512:1024], fx.primary(case), 1), (d[-512:], fx.secondary(case), fx.N-1)]:
                size, crc = struct.unpack_from("<II", h, 12)
                self.assertEqual(zlib.crc32(h[:16] + bytes(4) + h[20:size]), crc)
                self.assertEqual(struct.unpack_from("<QQ", h, 24), (loc, fx.N-loc))
                start, count, stride, value = struct.unpack_from("<QIII", h, 72)
                self.assertEqual((count, stride), (expected, 128))
                at = start if loc == 1 else start - fx.N + 69
                self.assertTrue((at == 2 if loc == 1 else at >= 36 and at + (count+3)//4 <= 68))
                entries = d[at*512:at*512+count*stride]
                self.assertEqual(len(entries), count * stride)
                self.assertEqual(zlib.crc32(entries), value)
        self.assertEqual(fx.medium(lab.make_table("ok"), "t17-padding")[36*512+55*128], 1)

    def test_coverage(self):
        fields, entries = set(), set()
        for case in (*fx.PASS, *fx.STOP):
            with self.subTest(case=case):
                row = parse(fx.panel(case))
                self.assertEqual(row["full_handoff"], case in fx.PASS)
                self.assertEqual(row["card_write_commands"], 0)
                self.assertIsNone(row["measured_read_metrics"])
                self.assertEqual(row["secondary_array_attempted"], row["last_step"] >= 6)
                if row["last_step"] >= 6:
                    self.assertTrue(row["sample_64k_verified"] and row["secondary_header_crc_ok"])
                if row["verdict"] in ("PAD", "DIFF", "OK"):
                    self.assertTrue(row["secondary_array_crc_ok"] and row["secondary_repeated_identically"])
                fields.update(row["header_differences"])
                entries.update(row["entry_differences"])
        self.assertEqual((len(fields), len(entries)), (11, 8))

    def test_refuse_unsafe_backups(self):
        for k, (_, _, why) in fx.STOP.items():
            if why == "TAIL UNSAFE":
                row = parse(fx.panel(k))
                self.assertTrue(row["secondary_header_crc_ok"])
                self.assertFalse(row["secondary_array_attempted"])
                self.assertIsNone(row["secondary"]["used"])
        self.assertTrue(parse(fx.panel("t17-overflow"))["header_differences"] == ["unsafe_table_position"])

    def test_changed_reads_and_padding(self):
        for case in ("t17-short", "t17-pad"):
            row = parse(fx.panel(case))
            self.assertEqual(row["verdict"], "PAD")
            self.assertEqual(row["different_slots"], 0)
            self.assertFalse(row["full_handoff"])
        for case in ("t17-add", "t17-unused", "t17-mixed"):
            self.assertEqual(parse(fx.panel(case))["verdict"], "DIFF")
        for case in ("t17-retry-table", "t17-retry-header", "t17-last-io"):
            row = parse(fx.panel(case))
            self.assertTrue(row["secondary_array_crc_ok"])
            self.assertFalse(row["secondary_repeated_identically"])
            self.assertEqual(row["verdict"], "STOP")
        self.assertEqual(parse(fx.panel("t17-mixed"))["affected_anchors"], ["boot", "super", "userdata"])
        self.assertEqual(parse(fx.panel("t17-name-unused"))["first_difference"], 52)
        self.assertIsNone(parse(fx.panel("t17-name-unused"))["first_range_difference"])
        self.assertEqual(parse(fx.panel("t17-overlap"))["secondary_defects"], ["overlap"])

    def test_contradictions(self):
        for case, old, new in [
            ("ok", "R8", "R5"), ("ok", "C1", "C0"), ("ok", "BACK1", "BACK0"), ("ok", "X1", "X0"),
            ("ok", "H000", "H020"), ("ok", "DATA1", "DATA0"), ("ok", "Z512", "Z92"),
            ("ok", "A122142687", "A122142686"), ("ok", "I0", "I7"), ("ok", "N55", "N49"),
            ("t17-pad", "PAD", "OK"), ("t17-pad", "H0A0", "H080"), ("t17-unused", "D1", "D2"),
            ("t17-type", "E02", "E00"), ("t17-type", "D1", "D0"), ("t17-name", "A1 Q", "A7 Q"),
            ("t17-overlap", "G44", "G0"), ("tail-io", "F4", "F0"), ("tail-signature", "H000", "H080"),
            ("tail-last", "TAIL UNSAFE", "DIFF"), ("t17-range", "G50", "G150"),
            ("t17-retry-table", "TABLE CHANGED", "READ ONLY"), ("t17-mixed", "I35", "I100"),
        ]:
            lines = fx.panel(case)
            changed = [s.replace(old, new) for s in lines]
            self.assertNotEqual(lines, changed)
            with self.subTest(case=case, old=old), self.assertRaises(ValueError):
                parse(changed)

    def test_hardware_r6_is_one_failed_array_without_a_comparison(self):
        obs = report("a05-tail-hardware")
        photo = report("a05-tail-panel")
        self.assertEqual(obs["panel"], photo["lines"])
        self.assertEqual(photo["optical_check"]["glyphs"], sum(map(len, obs["panel"])))
        self.assertEqual(obs["firmware_sha256"], report("emmc-tail-code")["fd_sha256"])
        row = parse(obs["panel"])
        self.assertEqual(row, obs["observed"])
        self.assertEqual(row["last_step"], 6)
        self.assertEqual(row["detail"], "TAIL ARRAY CRC")
        self.assertTrue(row["primary_rechecked"] and row["sample_64k_verified"])
        self.assertTrue(row["secondary_header_crc_ok"] and row["host_fields_restored"])
        self.assertFalse(row["secondary_array_crc_ok"] or row["full_handoff"])
        self.assertEqual(row["header_differences"], ["disk_guid", "entry_count", "array_crc_field"])
        self.assertIsNone(row["secondary"]["used"])
        self.assertIsNone(row["different_slots"])
        self.assertFalse(obs["derived_from_control_flow"]["backup_array_second_read_attempted"])
        self.assertEqual(obs["android_after_restore"]["bootimage_incremental"], obs["build"])
        self.assertEqual(obs["restore"]["boot_sha256"], report("a05-reopen-hardware")["restore"]["boot_sha256"])

    def test_hardware_independence(self):
        q = report("qemu-storage-tail")
        self.assertFalse(q["hardware_test"])
        self.assertEqual(q["runs_verified"], 1368)
        self.assertEqual(q["outcomes"], dict(read=96, stop=900, reject=372))
        self.assertEqual(q["trace_runs"], 12)
        self.assertEqual(q["dense"]["runs"], 16)
        self.assertEqual(q["firmware_sha256"]["RELEASE"], report("emmc-tail-code")["fd_sha256"])
        self.assertEqual([list(g) for g in lab.matrix("emmc-tail")],
                         [q["completed"], list(q["stopped"]), q["rejected_before_mmio"]])
        check(q["nominal"])
        check(q["dense"]["nominal"], dense=True)
        for case in fx.DENSE:
            self.assertEqual(q["dense"]["panels"][case], fx.panel(case, True))
        for key in ("reader_commands", "header_bytes", "reads", "bytes", "config_after", "blocks_after",
                    "dma_starts", "dma_stops", "handed", "window_requests", "ext_csd", "pll_reads",
                    "model_magic", "bad_mmio", "tuning_reads", "clock_path_mask"):
            bad = deepcopy(q["nominal"])
            bad[key] ^= 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                check(bad)


if __name__ == "__main__":
    unittest.main()
