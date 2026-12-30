"""Generate synthetic LK messages. No Android log or device ID is needed."""

from dataclasses import replace
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_lk_handoff import PREFIX, check_nodes, collect, compare, parse, reference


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
