"""Keep the P16 physical STOP separate from the virtual handoff and its fault controls."""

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
from check_emmc_reopen import parse
from confirm_panel_samples import score, templates
from dma_cache import expected_spans, verify_cache
from inspect_fd import EMMC_REOPEN
from package_boot_v4 import NATIVE_PROFILES
import reopen_fixture as fx
from summarize_reopen import check, TRACE


def load(name):
    return json.loads((ROOT / "docs/results" / (name + ".json")).read_bytes())


class Reopen(unittest.TestCase):
    def test_provenance(self):
        code = load("emmc-reopen-code")
        trial = load("a05-reopen-hardware")
        summary = load("qemu-storage-reopen")
        self.assertIn("emmc-reopen", NATIVE_PROFILES)
        self.assertIn("A05EmmcReopenDxe", EMMC_REOPEN)
        self.assertEqual(code["fd_sha256"], trial["firmware_sha256"])
        self.assertEqual(summary["firmware_sha256"]["RELEASE"], trial["firmware_sha256"])
        self.assertEqual(summary["diagnostic_tar_sha256"], trial["diagnostic"]["tar_sha256"])
        self.assertEqual(summary["rollback_tar_sha256"], trial["restore"]["tar_sha256"])
        self.assertEqual(summary["rollback_boot_sha256"], trial["restore"]["boot_sha256"])
        self.assertFalse(trial["restore"]["partition_readback"])
        self.assertEqual(trial["android_after_restore"]["bootimage_incremental"], trial["build"])
        self.assertEqual(trial["android_after_restore"]["sys_boot_completed"], 1)

    def test_physical_stop(self):
        photo = load("a05-reopen-panel")
        trial = load("a05-reopen-hardware")
        self.assertEqual(photo["lines"], trial["panel"])
        self.assertEqual(photo["optical_check"]["glyphs"], sum(map(len, photo["lines"])))
        self.assertEqual(photo["optical_check"]["sampled_cells"], 4830)
        decoded = parse(photo["lines"])
        self.assertEqual(decoded["detail"], "TAIL GEOMETRY")
        self.assertEqual((decoded["last_step"], decoded["reader_fault"], decoded["exception_level"]), (4, 0, 1))
        self.assertEqual((decoded["primary_slots"], decoded["secondary_header_bytes"]), (55, 92))
        self.assertEqual((decoded["candidate_mib"], decoded["candidate_base"]), (448, "4E000000"))
        self.assertTrue(decoded["primary_rechecked"] and decoded["secondary_header_crc_ok"])
        self.assertFalse(decoded["secondary_array_attempted"] or decoded["sample_64k_verified"])
        self.assertIsNone(decoded["measured_read_metrics"])
        self.assertIsNone(trial["measured_write_metrics"])
        self.assertFalse(trial["windows_boot_on_device"])
        self.assertFalse(decoded["full_handoff"])

    def test_typo_and_inconsistent_panel(self):
        lines = load("a05-reopen-panel")["lines"]
        for old, new in [("STOP", "OK"), ("R4", "R3"), ("N55", "N0"), ("Z92", "Z0"), ("W448", "W449"),
                         ("A4E", "A4F"), ("A4E", "A4D"), ("B1 ", "B33 "), ("E00000000", "E00000001"),
                         ("S09020000", "S09010000"), ("TAIL GEOMETRY", "TAIL ARRAY"), ("F0", "F7")]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                parse([s.replace(old, new) for s in lines])
        ok = load("qemu-storage-reopen")["nominal"]["panel"]
        for old, new in [("BACK1", "BACK0"), ("T00000000", "T00000001"), ("R6", "R5")]:
            with self.assertRaises(ValueError):
                parse([s.replace(old, new) for s in ok])

    def test_template_margin(self):
        for c, bits in templates().items():
            first, second = score([250 if bit else 100 for bit in bits], 210)[:2]
            self.assertEqual(first, (0, c))
            self.assertGreater(second[0], 20)

    def test_synthetic_handoff(self):
        q = load("qemu-storage-reopen")
        self.assertFalse(q["hardware_test"])
        self.assertEqual(q["runs_verified"], 996)
        self.assertEqual(q["outcomes"], dict(read=84, stop=540, reject=372))
        self.assertEqual(q["trace_runs"], 12)
        self.assertEqual(q["cache_trace"], TRACE)
        self.assertEqual([list(group) for group in lab.matrix("emmc-reopen")],
                         [q["completed"], list(q["stopped"]), q["rejected_before_mmio"]])
        self.assertTrue(parse(q["nominal"]["panel"])["full_handoff"])
        check(q["nominal"])
        for field in ("reads", "bytes", "reader_commands", "ext_csd", "dma_stops", "tuning_reads",
                      "handed", "header_bytes", "blocks_after", "config_after", "pll_reads"):
            bad = deepcopy(q["nominal"])
            bad[field] -= 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(bad)

    def test_compact_and_padded_arrays(self):
        for case, slots, size in (("ok", 128, 512), ("compact", 50, 512), ("tail-92", 128, 92)):
            data = fx.medium(lab.make_table("ok"), case)
            header = data[-512:]
            self.assertEqual(struct.unpack_from("<I", header, 12)[0], size)
            self.assertEqual(struct.unpack_from("<I", header, 80)[0], slots)
            self.assertEqual(struct.unpack_from("<QQ", header, 24), (fx.N - 1, 1))
            self.assertEqual(struct.unpack_from("<Q", header, 72)[0], fx.N - 33)
            self.assertEqual(zlib.crc32(header[:16] + bytes(4) + header[20:size]),
                             struct.unpack_from("<I", header, 16)[0])
            self.assertEqual(zlib.crc32(data[-33*512:][:slots * 128]), struct.unpack_from("<I", header, 88)[0])

    def test_cache_retirement(self):
        arena = 0x6c008000
        rows = [b"A05-CACHE %s %x %d dsb\n" % s for s in expected_spans(arena, True, reopen=True)]
        self.assertEqual(verify_cache(b"".join(rows), arena, True, reopen=True), TRACE)
        for subset in (rows[:-1], rows + rows[-2:], rows[:100] + rows[101:]):
            with self.assertRaises(ValueError):
                verify_cache(b"".join(subset), arena, True, reopen=True)
        for system, overlap in [(False, False), (True, True)]:
            with self.assertRaises(ValueError):
                list(expected_spans(arena, system, overlap, reopen=True))


if __name__ == "__main__":
    unittest.main()
