"""Independent P18 checks for length, sector order, verdicts and evidence."""

from copy import deepcopy
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_phone_storage as lab
import rescan_fixture as fx
from check_emmc_rescan import parse
from inspect_fd import EMMC_RESCAN, EMMC_TAIL
from package_boot_v4 import NATIVE_PROFILES
from summarize_rescan import check


def summary():
    return json.loads((ROOT / "docs/results/qemu-storage-rescan.json").read_bytes())


class Rescan(unittest.TestCase):
    def test_profile(self):
        self.assertIn("emmc-rescan", NATIVE_PROFILES)
        self.assertNotIn(EMMC_RESCAN["A05EmmcRescanDxe"], EMMC_TAIL.values())
        self.assertNotIn("A05EmmcTailDxe", EMMC_RESCAN)
        groups = lab.matrix("emmc-rescan")
        cases = [s for group in groups for s in group]
        self.assertEqual(len(cases), len(set(cases)))
        self.assertEqual(len(fx.STAGES), 43)
        self.assertEqual(fx.STAGES[7:39], [1]*32)

    def test_p17_shape(self):
        for case in ("s18-stale", "s18-blank", "s18-ff", "s18-wrong-range", "s18-pad"):
            disk = fx.model(case, True)
            self.assertEqual(len(disk), 69*512)
            valid = []
            for offset, size, lba, n in ((512, 512, 2, 55), (68*512, 92, fx.N-33, 128)):
                header = disk[offset:offset+size]
                stored, = struct.unpack_from("<I", header, 16)
                self.assertEqual(stored, zlib.crc32(header[:16]+bytes(4)+header[20:]))
                start, count, stride, crc = struct.unpack_from("<QIII", header, 72)
                self.assertEqual((start, count, stride), (lba, n, 128))
                pos = (2 if lba == 2 else 36)*512
                valid.append(zlib.crc32(disk[pos:pos+n*128]) == crc)
            self.assertEqual(valid, [True, case in ("s18-pad", "s18-wrong-range")])
            decoded = parse(fx.panel(case, True, disk))
            self.assertFalse(decoded["full_handoff"])
            self.assertTrue(decoded["identical_on_three_reads"])
            self.assertEqual(decoded["header_differences"], ["disk_guid", "entry_count", "array_crc_field"])
            self.assertEqual(decoded["crc_matches"], [valid[1]]*3)
            self.assertIsNone(decoded["measured_read_metrics"])

    def test_short_crc_never_passes(self):
        for case, key in (("s18-50", "backup_50_slots"), ("s18-55", "backup_55_slots"),
                          ("s18-14", "backup_14_sectors"), ("s18-padff", "primary_55_pad_ff"),
                          ("s18-ff-crc", "all_ff")):
            result = parse(fx.panel(case, True))
            self.assertIn(key, result["first_image"]["crc_hypotheses"])
            self.assertEqual(result["detail"], "STABLE CRC")
            self.assertFalse(result["full_handoff"])

    def test_zero_fill_and_shift(self):
        for case, zero, ff, chunks, offset in (("s18-blank", 32, 0, 0, None), ("s18-ff", 0, 32, 128, None),
                                               ("s18-shift", 19, 0, 50, 19), ("s18-pad", 19, 0, 50, 1)):
            data = parse(fx.panel(case, True))["first_image"]
            self.assertEqual((data["zero_sectors"], data["ff_sectors"], data["nonzero_chunks"],
                              data["primary_at_sector"]), (zero, ff, chunks, offset))

    def test_reverse_order(self):
        for step, pos in ((8, 32), (23, 17), (39, 1)):
            row = parse(fx.panel(f"s18-flip{step}"))
            self.assertEqual(row["first_single_sector"], pos)
            self.assertEqual(row["single_changed_sectors"], 1)
            self.assertEqual(row["crc_matches"], [True, True, False])
            self.assertFalse(row["identical_on_three_reads"])
        for step, checks in ((6, [False, True, True]), (7, [True, False, True])):
            row = parse(fx.panel(f"s18-flip{step}"))
            self.assertEqual(row["crc_matches"], checks)
            self.assertEqual(row["first_multi_sector"], 32)
            self.assertEqual(row["first_single_sector"], 32 if step == 6 else None)

    def test_all_scenarios(self):
        for case in [*fx.PASS, *fx.STOP]:
            with self.subTest(case=case):
                result = parse(fx.panel(case))
                step, fault, reason = fx.STOP.get(case, (43, 0, "READ ONLY"))
                self.assertEqual((result["last_step"], result["reader_fault"], result["detail"]),
                                 (step, fault, reason))
                self.assertEqual(result["full_handoff"], case in fx.PASS)
                self.assertEqual(result["first_image"] is None, step < 40)
                self.assertEqual(result["card_write_commands"], 0)

    def test_reject_false_evidence(self):
        for case, old, new in (
            ("ok", "H000", "H0B0"), ("ok", "BACK1", "BACK0"), ("ok", "X1", "X0"),
            ("ok", "O1 ", "O0 "), ("ok", "R43", "R42"), ("ok", "F0", "F4"),
            ("s18-stale", "C0", "C7"), ("s18-blank", "N0", "N1"), ("s18-ff", "V32", "V33"),
            ("s18-flip8", "J32", "J33"), ("s18-flip23", "S1", "S0"),
            ("s18-io39", "K0", "K1"), ("s18-io6", "N0", "N1"), ("s18-io6", "C0", "C3"),
            ("s18-flip40", "X0", "X1"), ("s18-flip42", "P0", "P1"), ("s18-flip43", "D0", "D1"),
            ("s18-pad", "GPT DIFF", "READ ONLY"), ("s18-blank", "STABLE CRC", "READ VARIES"),
        ):
            original = fx.panel(case)
            bad = [line.replace(old, new) for line in original]
            self.assertNotEqual(bad, original)
            with self.subTest(case=case, change=new), self.assertRaises(ValueError):
                parse(bad)
        for lines in ([], fx.panel("ok")[1:], fx.panel("ok") + [""], None):
            with self.assertRaises(ValueError):
                parse(lines)

    def test_physical_r43(self):
        def report(name):
            return json.loads((ROOT / "docs/results" / (name + ".json")).read_bytes())

        run = report("a05-rescan-hardware")
        panel = report("a05-rescan-panel")
        self.assertEqual(panel["lines"], run["panel"])
        self.assertEqual(run["firmware_sha256"], report("emmc-rescan-code")["fd_sha256"])
        self.assertEqual(run["restore"]["boot_sha256"], report("a05-tail-hardware")["restore"]["boot_sha256"])
        self.assertEqual((run["restore"]["exit_code"], run["restore"]["bytes"]), (0, 33554432))
        self.assertFalse(run["restore"]["partition_readback"])
        self.assertEqual(panel["optical_check"]["glyphs"], sum(map(len, run["panel"])))
        self.assertGreaterEqual(min(panel["optical_check"]["minimum_score_gaps"]), 10000)
        self.assertEqual(panel["grid"]["method"], "font-spread-v1")
        decoded = parse(panel["lines"])
        self.assertEqual(decoded, run["observed"])
        self.assertEqual((decoded["last_step"], decoded["detail"]), (43, "STABLE CRC"))
        self.assertTrue(all(decoded[key] for key in (
            "secondary_header_repeated", "primary_repeated", "host_restored",
            "reference_before", "reference_after", "independent_crc_check", "identical_on_three_reads")))
        self.assertEqual(decoded["crc_matches"], [False]*3)
        self.assertFalse(decoded["full_handoff"] or decoded["card_write_commands"])
        self.assertIsNone(run["measured_read_metrics"])
        self.assertIsNone(run["measured_write_metrics"])
        derivation = run["derived_from_control_flow"]
        self.assertEqual(len(derivation["reader_steps"]), 43)
        self.assertEqual(derivation["reader_steps"][7:39],
                         [f"CMD17 LBA {n}" for n in range(fx.N-2, fx.N-34, -1)])
        stats = decoded["first_image"]
        self.assertEqual(stats["identical_slots"], stats["used_primary_slots"])
        self.assertEqual(stats["identical_ranges"], 50)
        self.assertEqual(stats["primary_at_sector"], 1)
        self.assertEqual(stats["crc_hypotheses"], [])
        self.assertEqual(stats["nonzero_chunks"] - stats["identical_slots"], 1)
        self.assertEqual(derivation["same_primary_prefix_bytes"], 55*128)
        self.assertEqual(derivation["nonzero_groups_outside_prefix"], [stats["last_nonzero_chunk"]])
        self.assertEqual(stats["last_nonzero_chunk"], 56)
        self.assertIsNone(derivation["validated_secondary_partitions"])
        for old, new in (("N51", "N50"), ("Z18", "Z17"), ("T56", "T48")):
            with self.subTest(field=old), self.assertRaises(ValueError):
                parse([s.replace(old, new) for s in panel["lines"]])

    def test_undeclared_bytes_not_deducible_from_p18(self):
        # Both layouts yield the same panel. Do not infer a repair or a
        # partition from slot 56. This synthetic model does not read the card.
        observation = json.loads((ROOT / "docs/results/a05-rescan-panel.json").read_bytes())
        for in_both in (False, True):
            disk = fx.model("s18-pad", True)
            extra = 56*128 - 1
            disk[-512-fx.TABLE+extra] = 1
            if in_both:
                disk[1024+extra] = 1
            header = disk[-512:]
            header[88] ^= 1
            fx.p16.checksum(header)
            disk[-512:] = header
            self.assertEqual(disk[1024:1024+fx.TABLE] == disk[-512-fx.TABLE:-512], in_both)
            self.assertEqual(fx.panel("s18-stale", True, disk), observation["lines"])

    def test_blurred_font_ranks_before_reading_labels(self):
        from check_panel_blur import POINTS, identify, models

        for char in ("8", "B", "O", "0", "S", "5", " "):
            self.assertEqual(identify([models(43, 79)[char]])[0], char)
        with self.assertRaises(ValueError):
            identify([[255]*len(POINTS)])
        with self.assertRaises(ValueError):
            identify([models(43, 79)[ch] for ch in ("B", "8")])

    def test_published_evidence(self):
        data = summary()
        self.assertFalse(data["hardware_test"])
        self.assertEqual(data["runs_verified"], 12*sum(map(len, lab.matrix("emmc-rescan"))))
        self.assertEqual(data["trace_runs"], 12)
        check(data["nominal"])
        check(data["dense"]["nominal"], dense=True)
        for case in fx.DENSE:
            lines = data["dense"]["panels"][case]
            self.assertEqual(lines, fx.panel(case, True))
            self.assertEqual(parse(lines)["full_handoff"], case in fx.PASS)
        for key in ("bytes", "reader_commands", "tuning_reads", "bad_mmio", "dma_starts", "pll_reads"):
            damaged = deepcopy(data["nominal"])
            damaged[key] += 4
            with self.assertRaises(ValueError):
                check(damaged)


if __name__ == "__main__":
    unittest.main()
