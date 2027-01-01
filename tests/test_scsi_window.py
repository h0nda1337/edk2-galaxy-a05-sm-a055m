"""Check the QS1 SCSI link, compile-time exclusion and recorded evidence."""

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
from inspect_fd import EMMC_RESCAN, QEMU_SCSI
from package_boot_v4 import NATIVE_PROFILES
from summarize_observe import FIXTURE, RESULTS, digest
from summarize_reopen import TRACE
from summarize_scsi_window import PROFILE, verify

ROOT = lab.ROOT
DXE = ROOT / "A05Pkg/Drivers/A05Dxe"


def load_report():
    return json.loads((RESULTS / "qemu-scsi-window.json").read_bytes())


class ScsiWindow(unittest.TestCase):
    def test_isolation(self):
        self.assertNotIn(PROFILE, NATIVE_PROFILES)
        self.assertIn("emmc-rescan", NATIVE_PROFILES)
        self.assertEqual(set(QEMU_SCSI) - set(EMMC_RESCAN), {"A05ScsiProbeDxe"})
        code = json.loads((RESULTS / "qemu-scsi-code.json").read_bytes())
        data = load_report()
        self.assertEqual(code["profile"], PROFILE)
        self.assertEqual(code["fd_sha256"], data["firmware_sha256"]["RELEASE"])
        self.assertIn("A05ScsiProbeDxe", code["text_sections"])
        self.assertEqual(data["fixture_sha256"], digest(FIXTURE.read_bytes()))
        self.assertEqual(data["factory_snapshot_sha256"], lab.SYSTEM_SHA256)
        self.assertFalse(data["hardware_test"])
        with self.assertRaises(ValueError):
            parse(data["nominal"]["panel"])

    def test_matrix(self):
        data = load_report()
        passed, stopped, rejected = lab.matrix(PROFILE)
        for key, group in zip(
            ("completed", "stopped", "rejected_before_mmio"), (passed, stopped, rejected)
        ):
            self.assertEqual(data[key], list(group))
        self.assertEqual((len(passed), len(stopped), len(rejected)), (5, 80, 33))
        self.assertEqual(data["matrix_runs"], 8 * (len(passed) + len(stopped) + len(rejected)))
        self.assertEqual(data["matrix_outcomes"], dict(read=40, stop=640, reject=264))
        self.assertEqual(data["matrix_runs_by_verified_cdb"], {"0": 464, "1": 248, "2": 232})
        self.assertEqual(data["cache_trace"], TRACE)
        self.assertEqual((data["trace_runs"], data["dense"]["runs"], data["total_runs"]), (8, 26, 978))
        self.assertEqual(verify(data["nominal"]), 2)
        self.assertEqual(verify(data["dense"]["nominal"], dense=True), 2)
        for key, n in (
            ("missing-scsi-tag", 0),
            ("valued-scsi-tag", 0),
            ("pio-crc", 0),
            ("changed-sample", 0),
            ("s18-stale", 2),
            ("s18-io43", 1),
            ("s18-flip43", 1),
            ("undo", 2),
        ):
            row = data["faults"][key]
            self.assertEqual(row["case"], key)
            self.assertEqual(verify(row), n)
            self.assertNotEqual(row["result"], "read")

    def test_evidence(self):
        data = load_report()
        for k, v in (
            ("reader_commands", 42),
            ("reads", 849),
            ("bytes", 0),
            ("bad_mmio", 1),
            ("handed", True),
            ("clock", []),
            ("dma_starts", 416),
            ("result", "stop"),
            ("requested_counter_hz", 13000000),
            ("estimated_guest_instructions", 50),
        ):
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify(dict(data["nominal"], **{k: v}))
        for row, a, b in (
            (data["nominal"], " CDB2", ""),
            (data["nominal"], "A05QS1", "A05P18"),
            (data["faults"]["s18-flip43"], "CDB1", "CDB2"),
            (data["faults"]["changed-sample"], "CDB0", "CDB1"),
        ):
            bad = deepcopy(row)
            bad["panel"][0] = bad["panel"][0].replace(a, b)
            with self.assertRaises(ValueError):
                verify(bad)
        with self.assertRaises(ValueError):
            verify(dict(data["faults"]["missing-scsi-tag"], reads=1))
        with self.assertRaises(ValueError):
            verify(data["dense"]["nominal"])

    def test_decoder(self):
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
            DXE / "ScsiWindow.c",
        ]
        for flags in ([], ["-DA05_QEMU_SCSI", "-DA05_LAB_COW"]):
            result = subprocess.run([*command, *flags, "-fsyntax-only"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Only the read-only SCSI fixture", result.stderr)
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / ("test.exe" if os.name == "nt" else "test")
            subprocess.run(
                [*command, "-DA05_QEMU_SCSI", ROOT / "tests/ReplayScsiWindow.c", "-o", exe], check=True
            )
            result = subprocess.run([*runner, exe], check=True, stdout=subprocess.PIPE)
            self.assertIn(b"READ10 + READ16, 776", result.stdout)


if __name__ == "__main__":
    unittest.main()
