"""Artificial A05 tables and read-only ADB responses. No phone or PIT files required."""

import hashlib
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import boot_target as target


def mock_table():
    raw = bytearray(7800)
    target.HEADER.pack_into(raw, 0, 0x12349876, 55, b"COM_TAR2", b"MTK6765", 0)
    for number, name, start, sectors in (
        (34, b"persist", 1003728, 98304), (35, b"boot", 1102032, 65536),
        (36, b"vendor_boot", 1167568, 131072), (37, b"init_boot", 1298640, 16384),
        (38, b"recovery", 1315024, 157696),
        (44, b"super", 1490944, 18022400), (50, b"userdata", 21979136, 0),
    ):
        target.ENTRY.pack_into(raw, 28 + (3 + number) * 132, 0, 2, number, 5, 1, start, sectors,
                               0, 0, name, name + b".img", b"")
    return bytes(raw)


def change(data, offset):
    result = bytearray(data)
    result[offset] ^= 1
    return bytes(result)


class PitTest(unittest.TestCase):
    def setUp(self):
        self.factory = mock_table()
        self.saved = change(self.factory, 7310).ljust(16384, b"\0")
        self.enterContext(patch.object(target, "FACTORY_SHA256", hashlib.sha256(self.factory).hexdigest()))
        self.enterContext(patch.object(target, "TABLE_SHA256",
                                       hashlib.sha256(self.factory[:7288]).hexdigest()))

    def test_observed_formats(self):
        self.assertEqual(target.check_pit(self.factory), "factory")
        self.assertEqual(target.check_pit(self.saved), "saved")

    def test_storage_layout(self):
        self.assertEqual(target.check_pit(self.saved, storage=True), "saved")
        for part in (44, 50):
            with self.assertRaisesRegex(ValueError, "storage PIT"):
                target.check_pit(change(self.saved, 28 + 132 * (3 + part) + 20), storage=True)

    def test_bad_inputs(self):
        for bad in (b"", self.factory[:-1], self.saved[:-1], self.saved + b"\0",
                    change(self.factory, 7400), change(self.saved, 106), change(self.saved, 4),
                    change(self.saved, 28 + 132 * 38 + 20), change(self.factory, 28 + 132 * 38 + 24),
                    change(self.saved, self.saved.index(b"boot.img")), change(self.saved, 7800)):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                target.check_pit(bad)


class AdbTest(unittest.TestCase):
    def setUp(self):
        self.answers = {"getprop " + key: value for key, value in target.TARGET.items()}
        for index, name in enumerate(("persist", "boot", "vendor_boot", "init_boot", "recovery"), 34):
            self.answers["readlink -f /dev/block/by-name/" + name] = f"/dev/block/mmcblk0p{index}"
        self.answers["dumpsys battery"] = "  level: 87\r\n  scale: 100\r\n"

    def run_command(self, argv, *, capture_output, timeout):
        self.assertEqual(argv[:-1], ["adb", "-s", "fixture", "shell"])
        self.assertTrue(capture_output)
        self.assertLessEqual(timeout, 20)
        self.assertIn(argv[-1], self.answers)
        return subprocess.CompletedProcess(argv, 0, stdout=self.answers[argv[-1]].encode())

    def test_only_explicit_target(self):
        with patch.object(subprocess, "run", side_effect=self.run_command) as run:
            self.assertEqual(target.read_target("adb", "fixture"), 87)
            self.assertEqual(run.call_count, len(self.answers))
            run.reset_mock()
            for invalid in ("", "a b", "\n"):
                with self.assertRaises(ValueError):
                    target.read_target("adb", invalid)
            run.assert_not_called()

    def test_wrong_target_stops_immediately(self):
        self.answers["getprop ro.product.model"] = "other"
        with patch.object(subprocess, "run", side_effect=self.run_command) as run:
            with self.assertRaisesRegex(ValueError, "ro.product.model"):
                target.read_target("adb", "fixture")
            self.assertEqual(run.call_count, 1)

    def test_storage_requires_both_links_and_controller(self):
        self.answers.update({"readlink -f /dev/block/by-name/super": "/dev/block/mmcblk0p44",
                             "readlink -f /dev/block/by-name/userdata": "/dev/block/mmcblk0p50",
                             "getprop ro.boot.boot_devices": "bootdevice, soc/11230000.mmc, 11230000.mmc"})
        with patch.object(subprocess, "run", side_effect=self.run_command) as run:
            self.assertEqual(target.read_target("adb", "fixture", storage=True), 87)
            self.assertEqual(run.call_count, len(self.answers))
            for command in ("getprop ro.boot.boot_devices", "readlink -f /dev/block/by-name/super",
                            "readlink -f /dev/block/by-name/userdata"):
                with patch.dict(self.answers, {command: "wrong"}), self.assertRaises(ValueError):
                    target.read_target("adb", "fixture", storage=True)

    def test_bad_response(self):
        for command, replacement in (
            ("getprop ro.boot.flash.locked", "1"), ("getprop ro.boot.sales_code", "OTHER"),
            ("getprop sys.boot_completed", "0"), ("getprop ro.build.PDA", "OTHER"),
            ("readlink -f /dev/block/by-name/boot", "/dev/block/mmcblk0p36"),
            ("dumpsys battery", "level: 60\nlevel: 89\nscale: 100"),
            ("dumpsys battery", "level: 101\nscale: 100"),
        ):
            with self.subTest(command=command), patch.dict(self.answers, {command: replacement}), \
                 patch.object(subprocess, "run", side_effect=self.run_command), self.assertRaises(ValueError):
                target.read_target("adb", "fixture")


if __name__ == "__main__":
    unittest.main()
