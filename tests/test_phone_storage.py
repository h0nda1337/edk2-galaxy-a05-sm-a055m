"""Host-only controls for the synthetic MSDC0 fixture and the screen oracle."""

import hashlib
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_phone_storage import DMA_DT_ERRORS, DMA_STOP, DT_ERRORS, PASS, STOP, check_case, make_table
from inspect_fd import EMMC_DMA, EMMC_READ


class Storage(unittest.TestCase):
    def test_published_results_match_distinct_profiles(self):
        folder = Path(__file__).resolve().parents[1] / "docs/results"
        for profile, suffix, modules in (("emmc-read", "", EMMC_READ), ("emmc-dma", "-dma", EMMC_DMA)):
            report = json.loads((folder / f"qemu-storage{suffix}.json").read_text(encoding="utf-8"))
            code = json.loads((folder / f"{profile}-code.json").read_text(encoding="utf-8"))
            self.assertIs(report["hardware_test"], False)
            self.assertEqual(report["profile"], profile)
            self.assertEqual(code["profile"], profile)
            self.assertEqual(list(code["text_sections"]), ["A05Sec", *modules])
            self.assertEqual(report["firmware_sha256"]["RELEASE"], code["fd_sha256"])
            self.assertEqual(report["completed"], list(PASS))
            self.assertEqual(report["stop_messages"], (STOP | DMA_STOP) if suffix else STOP)
            self.assertEqual(report["rejected_before_mmio"], list(DT_ERRORS + (DMA_DT_ERRORS if suffix else ())))
            expected = {"read": len(PASS), "stop": len(report["stop_messages"]),
                        "reject": len(report["rejected_before_mmio"])}
            self.assertEqual(report["outcomes"], {key: value * 12 for key, value in expected.items()})
            self.assertEqual(report["runs_verified"], sum(expected.values()) * 12)
            self.assertEqual(report["nominal_per_run"]["window_requests"], 418 if suffix else 401)
            self.assertEqual(report["nominal_per_run"]["dma_starts"], 417 if suffix else 0)
            self.assertEqual(report["nominal_per_run"]["dma_stops"], 417 if suffix else 0)

    def test_gpt_and_public_lp_geometry(self):
        table = make_table("ok")
        self.assertEqual(len(table), 36 * 512)
        self.assertEqual(table[512:520], b"EFI PART")
        header = bytearray(table[512:604])
        crc, = struct.unpack_from("<I", header, 16)
        header[16:20] = bytes(4)
        self.assertEqual(crc, zlib.crc32(header))
        expected, = struct.unpack_from("<I", header, 88)
        self.assertEqual(expected, zlib.crc32(table[1024:34 * 512]))
        self.assertNotEqual(expected, zlib.crc32(make_table("bad-array")[1024:34 * 512]))
        geom = table[34 * 512:34 * 512 + 52]
        self.assertEqual(geom, table[35 * 512:35 * 512 + 52])
        self.assertEqual(geom[8:40], hashlib.sha256(geom[:8] + bytes(32) + geom[40:]).digest())
        self.assertEqual(zlib.crc32(geom), 0xccce93b7)
        self.assertEqual(struct.unpack("<III", geom[40:]), (65536, 2, 4096))

    def test_names_and_boundaries(self):
        table = make_table("ok")
        for number, start, count, name in [(35, 1102032, 65536, "boot"), (44, 1490944, 18022400, "super"),
                                           (50, 21979136, 122142720 - 21979136 - 34, "userdata")]:
            first, last, label = struct.unpack_from("<QQ8x72s", table, 1024 + 128 * (number - 1) + 32)
            self.assertEqual((first, last + 1 - first, label.decode("utf-16le").rstrip("\0")), (start, count, name))
        self.assertLess(1490944 + 2048 + 524288, 1490944 + 18022400)
        names = PASS + tuple(STOP) + DT_ERRORS + tuple(DMA_STOP) + DMA_DT_ERRORS
        self.assertEqual(len(names), len(set(names)))

    def test_monitor_requires_complete_transfer(self):
        lines = ["A05 EMMC 122142720 SECTORS 58.2 GIB HS400 PIO QD1"] + [
            x + " 9.9 MB/S  P50 42 US  P95 52 US" for x in ("SEQ 1M", "SEQ 128K", "RND 4K")]
        counters = [0xa0550001, 0, 1, 405, 401, (36 * 512 + 4096 + 33 * 2**20) // 4, 0x300083, 7]
        check_case("ok", lines, counters)
        for i in range(len(counters)):
            wrong = counters.copy()
            wrong[i] ^= 1
            with self.assertRaises(ValueError):
                check_case("ok", lines, wrong)
        for wrong in ("A05", "SEQ 1M 0.0 MB/S  P50 42 US  P95 52 US", "SEQ 1M 9.9 MB/S  P50 60 US  P95 52 US"):
            with self.assertRaises(ValueError):
                check_case("ok", [lines[0], wrong, *lines[2:]], counters)

    def test_rejection_precedes_media(self):
        counters = [0xa0550001, 0, 0, 0, 0, 0, 0x300083, 7]
        for name in DT_ERRORS:
            check_case(name, [], counters)
            with self.assertRaises(ValueError):
                check_case(name, [], counters[:2] + [1] + counters[3:])
        for name in ("busy", "queue-on", "stale", "prior-error"):
            lines = ["", "STOP  " + STOP[name], "", ""]
            check_case(name, lines, counters)
            with self.assertRaises(ValueError):
                check_case(name, lines, counters[:3] + [1] + counters[4:])

    def test_dma_needs_two_references_and_two_halves(self):
        lines = ["A05 EMMC 122142720 SECTORS 58.2 GIB HS400 DMA QD1"] + [
            x + " 9.9 MB/S  P50 42 US  P95 52 US" for x in ("SEQ 1M", "SEQ 128K", "RND 4K")]
        counters = [0xa0550001, 0, 1, 422, 418, (36 * 512 + 8192 + 33 * 2**20) // 4, 0x300083, 7]
        engine = [417, 417, 0x3400, 0x2000, 0x51234560, 0]
        check_case("ok", lines, counters, engine)
        for i in range(len(engine)):
            wrong = engine.copy()
            wrong[i] ^= 1
            with self.assertRaises(ValueError):
                check_case("ok", lines, counters, wrong)
        with self.assertRaises(ValueError):
            check_case("ok", lines, counters)
        with self.assertRaises(ValueError):
            check_case("ok", [lines[0].replace("DMA", "PIO"), *lines[1:]], counters, engine)

    def test_dma_bad_mapping_or_bad_copy(self):
        counters = [0xa0550001, 0, 0, 0, 0, 0, 0x300083, 7]
        engine = [0, 0, 0x3400, 0x2000, 0x51234560, 0]
        for case in DMA_DT_ERRORS:
            check_case(case, [], counters, engine)
            with self.assertRaises(ValueError):
                check_case(case, [], counters, [1, 1, *engine[2:]])
        lines = ["", "STOP  DMA SHORT", "", ""]
        counters[2:6] = [1, 8, 4, (36 * 512 + 8192 + 2**20) // 4]
        check_case("dma-missing-half", lines, counters, [3, 3, *engine[2:]])
        with self.assertRaises(ValueError):
            check_case("dma-missing-half", lines, counters, [3, 2, *engine[2:]])
