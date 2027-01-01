"""Check the QX1 DMA cross-check, compile-time exclusion and recorded evidence."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

import check_phone_storage as lab
from check_emmc_rescan import parse
from inspect_fd import EMMC_RESCAN, QEMU_CROSSCHECK
from package_boot_v4 import NATIVE_PROFILES
from summarize_observe import FIXTURE, RESULTS, digest
import crosscheck_fixture as fixture
from dma_cache import expected_spans, verify_cache
from summarize_crosscheck import PROFILE, TRACE, verify

ROOT = lab.ROOT
DXE = ROOT / "A05Pkg/Drivers/A05Dxe"


def load_report():
    return json.loads((RESULTS / "qemu-crosscheck.json").read_bytes())


class Crosscheck(unittest.TestCase):
    def test_isolation(self):
        self.assertNotIn(PROFILE, NATIVE_PROFILES)
        self.assertIn("emmc-rescan", NATIVE_PROFILES)
        self.assertEqual(set(QEMU_CROSSCHECK) - set(EMMC_RESCAN), {"A05CrosscheckDxe"})
        code = json.loads((RESULTS / "qemu-crosscheck-code.json").read_bytes())
        data = load_report()
        self.assertEqual(code["profile"], PROFILE)
        self.assertEqual(code["fd_sha256"], data["firmware_sha256"]["RELEASE"])
        self.assertIn("A05CrosscheckDxe", code["text_sections"])
        self.assertEqual(data["fixture_sha256"], digest(FIXTURE.read_bytes()))
        self.assertEqual(data["factory_snapshot_sha256"], lab.SYSTEM_SHA256)
        self.assertFalse(data["hardware_test"])
        with self.assertRaises(ValueError):
            parse(data["nominal"]["panel"])

    def test_matrix(self):
        data = load_report()
        passed, stopped, rejected = lab.matrix(PROFILE)
        for name, group in (
            ("completed", passed),
            ("stopped", stopped),
            ("rejected_before_mmio", rejected),
        ):
            self.assertEqual(data[name], list(group))
        self.assertEqual([len(s) for s in (passed, stopped, rejected)], [5, 91, 33])
        self.assertEqual(data["matrix_runs"], 1032)
        self.assertEqual(data["matrix_outcomes"], dict(read=40, stop=728, reject=264))
        self.assertEqual(data["cache_trace"], TRACE)
        self.assertEqual([data["trace_runs"], data["dense"]["runs"], data["total_runs"]], [8, 38, 1078])
        self.assertEqual(verify(data["nominal"]), "compared")
        self.assertEqual(verify(data["dense"]["nominal"], dense=True), "compared")
        for key, row in data["faults"].items():
            with self.subTest(key=key):
                self.assertEqual(row["case"], key)
                self.assertNotEqual(row["result"], "read")
                self.assertEqual(
                    verify(row),
                    "preflight"
                    if key in fixture.TAGS or key in fixture.EARLY
                    else "before_compare"
                    if key == "s18-io39"
                    else "compared",
                )
        self.assertEqual(data["nominal"]["dma_starts"], 425)
        self.assertEqual(data["nominal"]["reads"], 858)
        self.assertEqual(data["nominal"]["bytes"], 52704768)
        self.assertEqual(data["nominal"]["reader_commands"], 43)

    def test_distinct_failures(self):
        rows = load_report()["faults"]
        for case, detail in (
            ("x1-pass1", "W1 L1 V0"),
            ("x1-pass2", "W1 L32 V1"),
            ("x1-hole", "W1 L27 V1"),
            ("x1-dma", "W0 L0 V0"),
            ("x1-pio", "W0 L0 V1"),
            ("x1-all", "W0 L0 V0"),
        ):
            with self.subTest(case=case):
                panel = rows[case]["panel"]
                self.assertTrue(panel[0].endswith(detail), panel)
                self.assertEqual(panel[3], fixture.DIFF[case])
                self.assertTrue(
                    panel[1].endswith(
                        "A1 B1 T1" if case in ("x1-dma", "x1-pio", "x1-pass1") else "A0 B0 T0"
                    )
                )
        self.assertIn("C0 ", rows["x1-all"]["panel"][1])
        for case, flags in (
            ("s18-flip6", "A1 B0 T0"),
            ("s18-flip7", "A0 B1 T0"),
            ("s18-flip8", "A0 B0 T1"),
        ):
            self.assertTrue(rows[case]["panel"][1].endswith(flags))
        for case, (n, reason) in fixture.READ_FAULTS.items():
            row = rows[case]
            self.assertEqual(row["dma_starts"], 417 + n)
            self.assertEqual(row["reader_commands"], 0)
            self.assertEqual(row["handed"], 0)
            self.assertEqual(row["panel"][1], "STOP  " + reason)

    def test_reject_edited_reports(self):
        data = load_report()
        good = data["nominal"]
        for k, v in (
            ("level", True),
            ("reader_commands", 42),
            ("reads", 850),
            ("bytes", 52704768 - 8 * 4096),
            ("bad_mmio", 1),
            ("handed", True),
            ("pll_reads", 4),
            ("clock", []),
            ("dma_starts", 417),
            ("dma_stops", 424),
            ("result", "stop"),
            ("requested_counter_hz", 13000000),
            ("case", "unknown"),
            ("clock_path_mask", 63),
        ):
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify(dict(good, **{k: v}))
        for name, row in [("ok", good), *data["faults"].items()]:
            if row["panel"]:
                bad = deepcopy(row)
                bad["panel"][0] += "X"
                with self.subTest(excess=name), self.assertRaises(ValueError):
                    verify(bad)
            for key in ("dma_starts", "reads", "bad_mmio", "reader_commands"):
                with self.subTest(case=name, field=key), self.assertRaises(ValueError):
                    verify(dict(row, **{key: row[key] + 1}))
        with self.assertRaises(ValueError):
            verify(data["dense"]["nominal"])
        for key in ("x1-stuck", "x1-late", "x1-crc8"):
            bad = deepcopy(data["faults"][key])
            bad["panel"][3] = "NEXT READ"
            with self.assertRaises(ValueError):
                verify(bad)

    def test_cache(self):
        arena = 0x6A000000
        spans = list(expected_spans(arena, system=True, reopen=True, cross=True))

        def log(seq):
            return b"\n".join(b"A05-CACHE %s %x %d dsb" % s for s in seq)

        def check(seq):
            return verify_cache(log(seq), arena, system=True, reopen=True, cross=True)

        self.assertEqual(check(spans), TRACE)
        self.assertEqual(TRACE["payload_ranges"], 425)
        self.assertEqual(TRACE["ranges_ending_in_dsb_sy"], 2986)
        for i in range(8):
            n = len(spans) - 2 - 8 * (i + 1)
            self.assertEqual(spans[n], (b"C", arena + 8192, 64))
            with self.assertRaises(ValueError):
                check(spans[:n] + spans[n + 1 :])
            with self.assertRaises(ValueError):
                check(spans[:n] + [(b"C", arena + 8192, 63)] + spans[n + 1 :])
        with self.assertRaises(ValueError):
            check(list(expected_spans(arena, system=True, reopen=True)))
        with self.assertRaises(ValueError):
            list(expected_spans(arena, system=True, cross=True))

    def test_byte_comparison(self):
        cc = shlex.split(os.getenv("A05_CC", "cc"))
        runner = shlex.split(os.getenv("A05_RUNNER", ""))
        if not shutil.which(cc[0]) and "A05_CC" not in os.environ:
            self.skipTest("Install a C17 compiler or set A05_CC")
        command = [
            *cc,
            "-std=c17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-I",
            str(ROOT / "A05Pkg/Include"),
            "-I",
            str(DXE),
            DXE / "Crosscheck.c",
        ]
        for flags in (
            [],
            ["-DA05_QEMU_CROSSCHECK", "-DA05_LAB_COW"],
            ["-DA05_QEMU_CROSSCHECK", "-DA05_QEMU_SCSI"],
        ):
            result = subprocess.run([*command, *flags, "-fsyntax-only"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Only the read-only DMA crosscheck fixture", result.stderr)
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / ("test.exe" if os.name == "nt" else "test")
            subprocess.run(
                [*command, "-DA05_QEMU_CROSSCHECK", ROOT / "tests/ReplayCrosscheck.c", "-o", exe],
                check=True,
            )
            result = subprocess.run([*runner, exe], check=True, stdout=subprocess.PIPE)
            self.assertIn(b"3075 comparisons and 8 transport stops verified", result.stdout)


if __name__ == "__main__":
    unittest.main()
