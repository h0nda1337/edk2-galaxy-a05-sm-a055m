"""The LK mblock list and the full DRAM encodings must leave identical usable spans."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from check_phone_framebuffer import DTB_ADDRESS, FIXTURES, KERNEL_ADDRESS, make_fixture
from expanded_memory import SHAPES, expected_map, prepare_lab, select_shape
from memory_report import read_inventory


@unittest.skipUnless(all(shutil.which(program) for program in ("dtc", "fdtoverlay", "fdtget", "fdtput")),
                     "device-tree-compiler required")
class ShapeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name) / "base.dtb"
        self.lk = self.base.with_name("lk.dtb")
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", self.base,
                        FIXTURES / "a05m-base.dts"], check=True)

    def test_shapes(self):
        expected = {"mblocks": (20, 3807629312), "ranks": (2, 4 << 30), "contiguous": (1, 4 << 30)}
        original = None
        for shape in SHAPES:
            with self.subTest(shape=shape):
                make_fixture(self.base, self.lk, shape)
                prepare_lab(self.lk, "native")
                self.assertEqual(read_inventory(self.lk), expected[shape])
                regions = expected_map(self.lk, KERNEL_ADDRESS, DTB_ADDRESS)
                usable = [(lo, hi) for lo, hi, reserved in regions if not reserved]
                self.assertEqual(sum(b - a for a, b in usable), 3781025792)
                if original is None:
                    original = usable
                self.assertEqual(usable, original)

    def test_missing_reservation(self):
        make_fixture(self.base, self.lk)
        subprocess.run(["fdtput", "-r", self.lk, "/reserved-memory/mblock-16-framebuffer"], check=True)
        with self.assertRaisesRegex(ValueError, "reservation"):
            select_shape(self.lk, "ranks", KERNEL_ADDRESS, DTB_ADDRESS)


if __name__ == "__main__":
    unittest.main()
