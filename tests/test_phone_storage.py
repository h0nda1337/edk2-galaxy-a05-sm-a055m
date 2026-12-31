"""Host-only controls for the synthetic MSDC0 fixture and the screen oracle."""

import hashlib
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_phone_storage import (DMA_DT_ERRORS, DMA_STOP, DT_ERRORS, PASS, STOP, TIMED_STOP, check_case, make_table,
                                 matrix, verify_clock_mappings)
import gpt_fixture as gpt
from inspect_fd import (EMMC_CLOCK, EMMC_CRC, EMMC_DMA, EMMC_GPT, EMMC_OBSERVE, EMMC_PLL,
                        EMMC_READ, EMMC_SYSTEM, EMMC_VERIFY)


class Storage(unittest.TestCase):
    def test_published_results_match_distinct_profiles(self):
        folder = Path(__file__).resolve().parents[1] / "docs/results"
        for profile, suffix, modules in (("emmc-read", "", EMMC_READ), ("emmc-dma", "-dma", EMMC_DMA),
                                         ("emmc-clock", "-clock", EMMC_CLOCK), ("emmc-gpt", "-gpt", EMMC_GPT),
                                         ("emmc-verify", "-verify", EMMC_VERIFY), ("emmc-crc", "-crc", EMMC_CRC),
                                         ("emmc-system", "-system", EMMC_SYSTEM),
                                         ("emmc-observe", "-observe", EMMC_OBSERVE),
                                         ("emmc-pll", "-pll", EMMC_PLL)):
            passed, stopped, rejected = matrix(profile)
            report = json.loads((folder / f"qemu-storage{suffix}.json").read_text(encoding="utf-8"))
            code = json.loads((folder / f"{profile}-code.json").read_text(encoding="utf-8"))
            self.assertIs(report["hardware_test"], False)
            self.assertEqual(report["profile"], profile)
            self.assertEqual(code["profile"], profile)
            self.assertEqual(list(code["text_sections"]), ["A05Sec", *modules])
            self.assertEqual(report["firmware_sha256"]["RELEASE"], code["fd_sha256"])
            self.assertEqual(report["completed"], list(passed))
            self.assertEqual(report["stop_messages"], stopped)
            self.assertEqual(report["rejected_before_mmio"], list(rejected))
            names = (*passed, *stopped, *rejected)
            self.assertEqual(len(names), len(set(names)))
            expected = {"read": len(passed), "stop": len(report["stop_messages"]),
                        "reject": len(report["rejected_before_mmio"])}
            self.assertEqual(report["outcomes"], {key: value * 12 for key, value in expected.items()})
            self.assertEqual(report["runs_verified"], sum(expected.values()) * 12)
            replay = profile in ("emmc-verify", "emmc-crc", "emmc-system", "emmc-observe", "emmc-pll")
            dma = 1668 if replay else {"emmc-read": 0, "emmc-gpt": 1251}.get(profile, 417)
            pio = 385 if replay else (401 if profile == "emmc-read" else 1)
            self.assertEqual(report["nominal_per_run"]["window_requests"], dma + pio)
            self.assertEqual(report["nominal_per_run"]["dma_starts"], dma)
            self.assertEqual(report["nominal_per_run"]["dma_stops"], dma)
            if profile in ("emmc-crc", "emmc-system", "emmc-observe", "emmc-pll"):
                system = profile in ("emmc-system", "emmc-observe", "emmc-pll")
                sample = json.loads((folder / ("android-system-read.json" if system else
                                               "a05-super-reference.json")).read_bytes())
                self.assertEqual(report["factory_snapshot_sha256"], sample["snapshot_sha256"])
                if system:
                    self.assertEqual(report["timed_bytes_compared"], sample["verified_timed_bytes"])
                    self.assertEqual(report["window_first_lba_factory"], sample["window_first_lba_factory"])
                    self.assertEqual(report["expected_crc32"], {"linear_16MiB": sample["samples"][0]["crc32"],
                                                                "random_1MiB": sample["samples"][2]["crc32"]})
                    self.assertEqual(set(report["timed_faults"]), set(TIMED_STOP))
                    for case, (_, starts) in TIMED_STOP.items():
                        fault = report["timed_faults"][case]
                        self.assertEqual((fault["result"], fault["window_requests"], fault["dma_starts"],
                                          fault["dma_stops"]), ("stop", 385 + starts, starts, starts))
                    self.assertEqual(report["cache_runs"], 12)
                    self.assertEqual(report["cache_trace"]["ranges_ending_in_dsb_sy"], 11688)
                else:
                    self.assertEqual(report["expected_crc32"], sample["crc32"])
                self.assertEqual(set(report["shared_faults"]),
                                 {"sample-absent", "sample-seq", "sample-rnd", "verify-shadow"})
                for fault in report["shared_faults"].values():
                    self.assertEqual((fault["window_requests"], fault["dma_starts"], fault["dma_stops"]),
                                     (385, 0, 0))

    def test_dma_instruction_counts_are_emulation_only(self):
        folder = Path(__file__).resolve().parents[1] / "docs/results"
        work = json.loads((folder / "qemu-dma-work.json").read_text(encoding="utf-8"))
        report = json.loads((folder / "qemu-storage-verify.json").read_text(encoding="utf-8"))
        self.assertIs(work["hardware_test"], False)
        self.assertEqual(work["optimized"]["firmware_sha256"], report["firmware_sha256"]["RELEASE"])
        self.assertNotEqual(work["baseline"]["firmware_sha256"], work["optimized"]["firmware_sha256"])
        self.assertEqual(work["runs_verified"], len(work["trees"]) * len(work["levels"]) * len(work["inputs"]))
        for k, count in work["nominal_per_run"].items():
            self.assertEqual(count, report["nominal_per_run"][k])
        before, after = [work[name]["estimated_guest_instructions"] for name in ("baseline", "optimized")]
        for size, old, new in zip((2**20, 2**17, 4096), before, after, strict=True):
            for row in (old, new):
                self.assertEqual(set(row), {"size", "p50", "p95"})
                self.assertEqual(row["size"], size)
                self.assertTrue(0 < row["p50"] <= row["p95"])
            for q in ("p50", "p95"):
                self.assertLess(new[q], old[q])

    def test_verify_replay_precedes_every_timed_round(self):
        # Synthetic timing fields. The assertions cover the independent
        # counters, workload and evidence marker, not the displayed rates.
        lines = ["A05 EMMC 122142720 58.2 GIB HS400 DMA QD1 T57 V00 C33 X3",
                 "SEQ 1M 125.000 MB/S P50 7500000 P95 9000000 NS",
                 "SEQ 128K 105.000 MB/S P50 1100000 P95 1300000 NS",
                 "RND 4K 12.000 MB/S P50 300000 P95 350000 NS"]
        clock = [0x300083, 14912, 0, 0, 0, 4123]
        # EXT_CSD, GPT, LP geometry, five reference pages, 17 MiB PIO,
        # 33 MiB DMA validation and three timed runs of 33 MiB each.
        words = ((1 + 1 + 32 + 2) * 512 + 5 * 4096 + (17 + 33 * 4) * 2**20) // 4
        counters = [0xa0550001, 0, 1, 2057, 2053, words, clock[0], 7]
        engine = [1668, 1668, 0x3400, 0x2000, 0x51234560, 0]
        check_case("ok", lines, counters, engine, clock, True, True)
        factory = [lines[0].replace(" C33", " F33"), *lines[1:]]
        check_case("ok", factory, counters, engine, clock, True, True, True)
        system = [lines[0].replace(" C33", " S99"), *lines[1:]]
        check_case("ok", system, counters, engine, clock, True, True, True, True)
        with self.assertRaises(ValueError):
            check_case("ok", system, counters, engine, clock, True, True, True)
        with self.assertRaises(ValueError):
            check_case("ok", factory, counters, engine, clock, True, True, True, True)
        with self.assertRaises(ValueError):
            check_case("ok", lines, counters, engine, clock, True, True, True)
        with self.assertRaises(ValueError):
            check_case("ok", factory, counters, engine, clock, True, True)
        for target, index in [(counters, 3), (counters, 4), (counters, 5), (engine, 0), (engine, 1)]:
            target[index] -= 1
            with self.assertRaises(ValueError):
                check_case("ok", lines, counters, engine, clock, True, True)
            target[index] += 1
        with self.assertRaises(ValueError):
            check_case("ok", [lines[0].replace(" C33", ""), *lines[1:]], counters, engine, clock, True, True)
        with self.assertRaises(ValueError):
            check_case("ok", lines, counters, engine, clock, True)

    def test_extended_gpt_bounds_and_crcs(self):
        for case in gpt.PASS:
            with self.subTest(case=case):
                table = gpt.variant(make_table(case), case)
                _, _, size, crc, _, _, _, first, _, _, array, count, stride, target = gpt.HEADER.unpack_from(table, 512)
                self.assertLessEqual(array * 512 + count * stride, min(first, 34) * 512)
                self.assertEqual(len(table), 36 * 512)
                head = bytearray(table[512:512 + size])
                head[16:20] = bytes(4)
                self.assertEqual(zlib.crc32(head), crc)
                entries = table[array * 512:array * 512 + count * stride]
                self.assertEqual(zlib.crc32(entries), target)
                self.assertEqual(struct.unpack_from("<QQ", entries, 43 * stride + 32),
                                 (1490944, 1490944 + 18022400 - 1))

    def test_observed_clock_does_not_validate_an_invalid_gpt(self):
        case = "gated-observed-alt"
        table = gpt.variant(make_table(case), case)
        lines = ["A05 EMMC 122142720 58.2 GIB HS PIO QD1 T57 V00",
                 "STOP  GPT HEADER F0010 I0 SET 1 BACK 1",
                 f"REV 00010000 SIZE 0000005C MY 00000001 ALT {122142718:08X}",
                 f"U 00000022 {122142720 - 34:08X} A 00000002 N 00000080 E 00000080"]
        counters = [0xa0550001, 0, 1, 1, 0, 256, 0x02200199, 7]
        clock = [0x02200199, 10, 1, 1, 0, 4]
        gpt.check_panel(case, table, lines, counters, clock)
        for i in range(2, 8):
            wrong = counters.copy()
            wrong[i] ^= 1
            with self.assertRaises(ValueError):
                gpt.check_panel(case, table, lines, wrong, clock)
        with self.assertRaises(ValueError):
            gpt.check_panel(case, table, [lines[0], lines[1].replace("F0010", "F0000"), *lines[2:]], counters, clock)

    def test_shared_clocks_are_read_only(self):
        # Synthetic TTBR0, 39-bit VA, 4 KiB pages. Entries stay in the SEC pool.
        root = 0x6a000000
        entries = {root: (root + 4096) | 3}
        for va, table in ((0x10000000, root + 8192), (0x10001000, root + 8192), (0x11230000, root + 12288)):
            entries[root + 4096 + (va >> 21) * 8] = table | 3
            index = table + ((va >> 12) & 511) * 8
            entries[index] = va | (3 << 53) | 0x403 | (128 if va < 0x11230000 else 0)

        def read(addr):
            return (entries.get(addr & ~7, 0) >> (32 if addr & 4 else 0)) & 0xffffffff

        regs = [1, 1, 25, root, 0, 0, 0]
        verify_clock_mappings(read, 1, regs)
        for bad in ([2, *regs[1:]], [1, 0, *regs[2:]], [1, 1, 25, 0, 0, 0, 0], [*regs[:5], 255, 0]):
            with self.assertRaises(ValueError):
                verify_clock_mappings(read, 1, bad)
        for offset, mask in ((8192, 128), (8200, 128), (8200, 1 << 53), (8200, 4096), (8208, 3),
                             (12288 + 0x30 * 8, 128)):
            entries[root + offset] = entries.get(root + offset, 0) ^ mask
            with self.assertRaises(ValueError):
                verify_clock_mappings(read, 1, regs)
            entries[root + offset] ^= mask

    def test_clock_output_requires_stable_and_idle_host(self):
        counters = [0xa0550001, 0, 0, 0, 0, 0, 0x300081, 7]
        engine = [0, 0, 0x3400, 0x2000, 0x51234560, 0]
        clock = [0x300081, 0, 0, 0, 7, 2]
        lines = ["A05 EMMC  READ ONLY  CHECKING HOST", "STOP  HOST BUSY",
                 "CFG 00300081  MODE 1 CKPDN 0 RST 0 CKSTB 1", "LAST 00300081 TOP 0602 GATES 01 SET 0 BACK 0"]
        check_case("gated-busy", lines, counters, engine, clock)
        for index in range(1, 5):
            wrong = clock.copy()
            wrong[index] ^= 1
            with self.assertRaises(ValueError):
                check_case("gated-busy", lines, counters, engine, wrong)
        with self.assertRaises(ValueError):
            check_case("gated-busy", lines[:2] + ["", ""], counters, engine, clock)

    def test_clock_restore_quarantine_and_deadlines(self):
        report = json.loads((Path(__file__).resolve().parents[1] / "docs/results/qemu-storage-clock.json")
                            .read_text(encoding="utf-8"))
        cases = report["clock_examples"]
        for name in ("off", "gated-busy", "gated-no-lock", "gated-lost"):
            self.assertEqual(cases[name]["ext_csd"], 0)
        for name in ("gated", "gated-relock", "gated-cmd-timeout"):
            case = cases[name]
            self.assertEqual((case["ckpdn_set"], case["ckpdn_clear"]), (1, 1))
            self.assertEqual(case["cfg_before"], case["config_after"])
        self.assertEqual(cases["gated-dma-no-stop"]["ckpdn_clear"], 0)
        self.assertEqual(cases["gated-undo"]["result"], "stop")
        self.assertNotEqual(cases["gated-undo"]["cfg_before"], cases["gated-undo"]["config_after"])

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
