"""Exercise the exact portable parts of the ARM64 miniport, without WinPE or a disk."""
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Windows/A05Msdc"
N = 122142720


def fixture(case="good", overlay=False):
    """Assemble the 34 leading and 33 trailing sectors independently of the C code."""
    mbr = bytearray(512)
    mbr[450] = 0xEE
    struct.pack_into("<II", mbr, 454, 1, N - 1)
    mbr[510:] = b"\x55\xaa"
    table = bytearray(128 * 128)
    table[:16] = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")
    table[16:32] = bytes(range(16))
    struct.pack_into("<QQ", table, 32, 2048, 1050623)
    disk = bytes(range(16, 32))
    if overlay:
        disk = bytes.fromhex("6547dc2459a97543ab240c0cdd812c49")
        entries = [
            ("28732ac11ff8d211ba4b00a0c93ec93b", "9cb43156b7d16640902159ddabfa7e6a", 2048, 534527),
            ("16e3c9e35c0bb84d817df92df00215ae", "3152bd0a0870d044bf35fc1991b54e91", 534528, 567295),
            ("a2a0d0ebe5b9334487c068b6b72699c7", "f21524c5dd91ee45aba5f69f9e0b88bf", 567296, 50898943),
        ]
        for i, (kind, guid, start, end) in enumerate(entries):
            struct.pack_into("<16s16sQQ", table, i * 128, bytes.fromhex(kind),
                             bytes.fromhex(guid), start, end)
        if case == "disk":
            disk = bytes(range(16, 32))
        if case == "msr":
            table[128 + 32] ^= 1
        if case == "ntfs":
            table[256 + 40] ^= 1
        if case == "attributes":
            table[256 + 48] = 1
    if case == "extent":
        table[40] ^= 1
    if case == "extra":
        table[384] = 1
    if case == "type":
        table[0] ^= 1
    if case == "empty-id":
        table[16:32] = bytes(16)

    def header(secondary):
        h = bytearray(512)
        struct.pack_into("<8sII", h, 0, b"EFI PART", 0x10000, 92)
        struct.pack_into("<4Q", h, 24, N - 1 if secondary else 1,
                         1 if secondary else N - 1, 34, N - 34)
        h[56:72] = disk
        struct.pack_into("<QIII", h, 72, N - 33 if secondary else 2, 128, 128,
                         zlib.crc32(table) ^ (case == "array-crc"))
        if secondary and case == "guid":
            h[56] ^= 1
        if secondary and case == "high":
            h[76] = 1
        if case == "reserved":
            h[511] = 1
        if case == "offset":
            h[72] ^= 1
        struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
        return h

    return mbr + header(False) + table + table + header(True)


class WindowsMsdc(unittest.TestCase):
    def replay(self, overlay, timing=False):
        flags = ["-std=c17", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(SRC)]
        cc = shlex.split(os.getenv("A05_CC", "cc"))
        run = shlex.split(os.getenv("A05_RUNNER", ""))
        if not shutil.which(cc[0]) and "A05_CC" not in os.environ:
            self.skipTest("Install a C17 compiler or set A05_CC")
        if timing:
            flags.append("-DA05_LAB_TIMING=1")
        cases = {"guid": 10, "high": 10, "reserved": 10, "offset": 10,
                 "array-crc": 11, "extent": 12, "extra": 12, "type": 12, "empty-id": 12}
        if overlay:
            flags.append("-DA05_LAB_COW=1")
            cases.update(disk=12, msr=12, ntfs=12, attributes=12)
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / ("replay.exe" if os.name == "nt" else "replay")
            subprocess.run([*cc, *flags, SRC / "Msdc.c", SRC / "Scsi.c",
                            ROOT / "tests/ReplayWindowsMsdc.c", "-o", exe], check=True)
            subprocess.run([*run, exe], input=fixture(overlay=overlay), check=True)
            # A valid template of the other kind must never enable this one.
            subprocess.run([*run, exe, "12"], input=fixture(overlay=not overlay), check=True)
            for case, error in cases.items():
                with self.subTest(case=case):
                    subprocess.run([*run, exe, str(error)], input=fixture(case, overlay), check=True)

    def test_read_only(self):
        self.replay(False)

    def test_overlay(self):
        self.replay(True)

    def test_timed_overlay(self):
        self.replay(True, timing=True)


if __name__ == "__main__":
    unittest.main()
