"""Fixtures for the independent serial memmap and GOP validators."""

import unittest

from shell_output import check_shell_map, scanout

MEMORY = b"""\
Available  0000000040002000-0000000040003FFF 0000000000000002 0000000000000008
Reserved   0000000040000000-0000000040000FFF 0000000000000001 0000000000000000
BS_Code    0000000040001000-0000000040001FFF 0000000000000001 0000000000000008
  Reserved  :              1 Pages (4,096 Bytes)
  Available :              2 Pages (8,192 Bytes)
Total Memory:              0 MB (12,288 Bytes)
"""
EXPECTED = [(0x40000000, 0x40001000, True), (0x40001000, 0x40004000, False)]


class ShellOutputTest(unittest.TestCase):
    def test_map(self):
        for eol in (b"\n", b"\r\n"):
            self.assertEqual(check_shell_map(MEMORY.replace(b"\n", eol), EXPECTED),
                             (8192, 12288, 4096))

    def test_detect_inconsistent_map(self):
        for original, change in ((b"40001000", b"40003000"), (b"40003FFF", b"40004FFF"),
                                 (b"Reserved ", b"Available"), (b"BS_Code", b"Missing"),
                                 (b"8,192", b"4,096"), (b"12,288", b"16,384"),
                                 (b"1 Pages", b"0 Pages"), (b"Available :", b"Unknown   :")):
            with self.subTest(original=original), self.assertRaises(ValueError):
                check_shell_map(MEMORY.replace(original, change, 1), EXPECTED)
        with self.assertRaises(ValueError):
            check_shell_map(MEMORY * 2, EXPECTED)

    def test_reject_blank_or_partial_frame(self):
        with self.assertRaises(ValueError):
            scanout(b"", 2880)
        with self.assertRaises(ValueError):
            scanout(bytes(2880 * 1600), 2880)


if __name__ == "__main__":
    unittest.main()
