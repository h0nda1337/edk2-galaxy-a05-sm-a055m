"""Generate synthetic LK messages. No Android log or device ID is needed."""

from dataclasses import replace
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_lk_handoff import (PREFIX, android_memory, check_nodes, collect, compare,
                              memory_ledger, parse, reference)


def sample(report):
    base, found, fps, vram, panel = report.display
    start, end = report.initrd
    lines = [f"videolfb - fb_base    = {base:#x}", f"videolfb - islcmfound = {found}",
             f"videolfb - fps        = {fps}", f"videolfb - vram       = {vram}",
             f"videolfb - lcmname    = {panel}",
             f"booting linux @ 0x40080000, ramdisk @ {start:#x} ({end - start})"]
    nodes = [f"60 {PREFIX}chosen/atag,videolfb", f"4 {PREFIX}chosen/linux,initrd-start",
             f"4 {PREFIX}chosen/linux,initrd-end"]
    for i, (addr, size) in enumerate(report.banks):
        lines.append(f"mblock[{i}].start: {addr:#x}, size: {size:#x}")
    for i, (addr, size, mapped, name) in enumerate(report.reservations):
        lines.append(f"mblock_reserve-R[{i}].start: {addr:#x}, size: {size:#x} map:{int(mapped)} name:{name}")
        node = f"{PREFIX}reserved-memory/mblock-{i+1}-{name}/"
        nodes.append("16 " + node + "reg")
        if not mapped:
            nodes.append("0 " + node + "no-map")
    lines.append("[LK]jump to K64 0x40080000")
    return "\r\n".join("[12345] " + line for line in lines), "\n".join(nodes)


@unittest.skipUnless(shutil.which("dtc") and shutil.which("fdtget"), "device-tree-compiler needed")
class LkHandoffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.overlay = reference()
        cls.log, cls.nodes = sample(cls.overlay)

    def test_complete(self):
        report = parse("other log information\n" + self.log)
        result = compare(report, self.overlay)
        self.assertEqual(result["declared_bytes"], 3807629312)
        self.assertEqual((result["nonempty_banks"], result["reservations"], result["no_map"]),
                         (20, 24, 17))
        check_nodes(report, self.nodes)

    def test_incomplete_or_inconsistent(self):
        for old, new in (("K64 0x40080000", "K64 0x40000000"), ("mblock[1].", "mblock[0]."),
                         ("mblock[18]", "missing"), ("mblock_reserve-R[3]", "missing"),
                         ("0x75e50000", "0x7e605000"), ("name:framebuffer", "name:unused"),
                         ("fps        = 6015", "fps        = 60"), ("map:0", "map:1")):
            self.assertIn(old, self.log)
            with self.subTest(original=old), self.assertRaises(ValueError):
                compare(parse(self.log.replace(old, new, 1)), self.overlay)
        with self.assertRaises(ValueError):
            parse(self.log + "\n" + self.log)
        with self.assertRaises(ValueError):
            compare(replace(self.overlay, initrd=(0, 1)), self.overlay)

    def test_metadata(self):
        for bad in (self.nodes.replace("60 ", "40 ", 1), self.nodes.replace("no-map", "status", 1),
                    self.nodes.split("\n", 1)[1], self.nodes + "\n" + self.nodes):
            with self.assertRaises(ValueError):
                check_nodes(self.overlay, bad)

    def test_complete_dram(self):
        ledger = memory_ledger(self.overlay)
        self.assertEqual(ledger["physical_bytes"], 4 << 30)
        self.assertEqual(ledger["lk_no_map_bytes"] + ledger["lk_mapped_reserved_bytes"], 487337984)
        for bad in (self.overlay.banks[1:], self.overlay.banks + self.overlay.banks[:1],
                    self.overlay.banks[:-1]):
            with self.assertRaises(ValueError):
                memory_ledger(replace(self.overlay, banks=bad))


class AndroidMemoryTest(unittest.TestCase):
    ranks = "[123] dram_size 0 0x80000000i\n[123] dram_size 1 0x80000000i\n"
    zones = """4096
MemTotal:        3749700 kB
Node 0, zone    DMA32
        spanned  786432
        present  786432
        managed  696182
  start_pfn:           262144
Node 0, zone    Normal
        spanned  262144
        present  262144
        managed  241243
  start_pfn:           1048576
Node 0, zone    Movable
        spanned  0
        present  0
        managed  0
"""

    def test_matches(self):
        actual = android_memory(self.ranks, self.zones, 4 << 30)
        self.assertEqual(actual["managed_bytes"], 3749700 * 1024)
        self.assertEqual(sum(z["present_pages"] for z in actual["zones"]), 1 << 20)

    def test_inconsistent(self):
        for old, new in (("4096", "16384"), ("3749700", "3749696"), ("1048576", "1048577"),
                         ("managed  0", "managed  1"), ("present  786432", "present  786431"),
                         ("managed  241243", "managed  241243\nmanaged  241243")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                android_memory(self.ranks, self.zones.replace(old, new), 4 << 30)
        for ranks in ("", self.ranks * 2, self.ranks.replace("80000000", "70000000")):
            with self.assertRaises(ValueError):
                android_memory(ranks, self.zones, 4 << 30)


class AdbSelectionTest(unittest.TestCase):
    @patch("check_lk_handoff.subprocess.run")
    def test_stop_at_wrong_model(self, execute):
        execute.return_value.returncode = 0
        execute.return_value.stdout = b"different model\n"
        with self.assertRaises(ValueError):
            collect("adb", "chosen")
        execute.assert_called_once_with(["adb", "-s", "chosen", "shell", "getprop ro.product.model"],
                                        capture_output=True, timeout=20)


if __name__ == "__main__":
    unittest.main()
