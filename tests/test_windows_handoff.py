"""Cross-check the two read-only UEFI handoffs in the A05 QEMU trace."""

import json
from pathlib import Path
import re
import unittest


REPORT = Path(__file__).resolve().parents[1] / "docs/results/qemu-windows-arm64.json"


class WindowsHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(REPORT.read_text(encoding="utf-8"))

    def test_compact_volume(self):
        disk = self.report["compact_disk"]
        usb = self.report["usb_control"]
        sector = disk["sector_bytes"]
        end = disk["ntfs_first_lba"] + disk["ntfs_sectors"]
        self.assertIs(self.report["hardware_test"], False)
        self.assertEqual(sector, 512)
        self.assertEqual(disk["ntfs_sectors"] * sector, 24 << 30)
        self.assertEqual(disk["guard_bytes"], 34786 << 20)
        self.assertLessEqual(end * sector + disk["guard_bytes"], (disk["sectors"] - 33) * sector)
        self.assertEqual(disk["guard_overlay_bytes"], 0)
        self.assertLess(0, usb["before_allocated_clusters"])
        self.assertLess(usb["before_allocated_clusters"], usb["after_shutdown_allocated_clusters"])
        self.assertLess(usb["after_shutdown_allocated_clusters"], usb["clusters"])
        self.assertEqual((usb["clusters"] + 1) * usb["cluster_bytes"], 24 << 30)

    def test_same_disk_after_restart(self):
        disk = self.report["compact_disk"]
        control = self.report["msdc_only"]
        run = self.report["msdc_then_usb"]
        uart = run["firmware_events"]
        model = run["qemu_events"]
        self.assertEqual((run["drives"], run["boots"], len(uart), len(model)), (1, 2, 10, 4))
        self.assertIs(control["exit_boot_services"], True)
        self.assertEqual(control["bugcheck"], "0x7B")
        for i, size in enumerate((16384, 24576)):
            ntfs, bcd, start, pio, exit_event = uart[5*i:5*i+5]
            self.assertEqual(ntfs, f'NTFS at {disk["ntfs_first_lba"]} Success')
            self.assertEqual(bcd, rf"\EFI\Microsoft\Boot\BCD {size}")
            self.assertEqual(start, "StartImage Windows Boot Manager ARM64")
            self.assertEqual(exit_event, "EXIT BOOT SERVICES")
            parsed = re.fullmatch(r"PIO HEX TOTAL CMD17 CMD18 BYTES REJECTS NTFS-SECTORS"
                                  r"((?: [0-9A-F]{8}){6})", pio)
            self.assertIsNotNone(parsed)
            total, one, many, read, rejected, sectors = (int(v, 16) for v in parsed[1].split())
            self.assertEqual(total, 1 + one + many)  # One CMD8 per boot.
            self.assertEqual(rejected, 0)
            nbytes = sectors * disk["sector_bytes"]
            self.assertTrue(0 < nbytes < read)
            if i == 0:
                self.assertEqual((read, nbytes), (control["firmware_bytes"], control["ntfs_bytes"]))
            self.assertEqual(model[2*i+1], f"EBS epoch {i+1} PIO {read} NTFS {nbytes} "
                             "USB during EFI read 0 written 0")

        first = run["first_usb_sample_after_second_handoff"]
        last = run["usb_at_country_screen"]
        self.assertEqual(model[0], "epoch 1 USB read 0 written 0")
        self.assertEqual(model[2], f'epoch 2 USB read {first["reads"]} written {first["writes"]}')
        for counter in ("reads", "writes"):
            self.assertTrue(0 < first[counter] < last[counter])


if __name__ == "__main__":
    unittest.main()
