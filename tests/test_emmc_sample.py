"""Host tests for the bounded SM-A055M factory reference, without vendor bytes."""

from io import BytesIO
import json
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_emmc_sample import (CHUNK, HEADER, LINEAR, PAGE, RAW, SKIP, SNAPSHOT_SHA256, WINDOW_SHA256,
                               chunk, load_sample, random_pages, report, sample)


class FactoryReference(unittest.TestCase):
    def test_public_geometry_and_page_order(self):
        data = json.loads((ROOT / "docs/results/a05-super-reference.json").read_bytes())
        self.assertIs(data["hardware_test"], False)
        self.assertEqual(data["profile"], "emmc-crc")
        self.assertEqual(data["snapshot_sha256"], SNAPSHOT_SHA256)
        self.assertEqual(data["window_sha256"], WINDOW_SHA256)
        self.assertEqual(data["window_bytes"], 65536 * PAGE)
        self.assertEqual(data["window_first_lba"] - data["super_first_lba"], 2048)
        pages = list(random_pages())
        self.assertEqual((pages[:2], pages[-2:]), ([11602, 60553], [31776, 255]))
        self.assertEqual(len(set(pages)), 256)
        self.assertEqual(sum(p < 4096 for p in pages), 10)
        self.assertEqual(len(set(pages) | set(range(4096))), data["distinct_pages"])
        self.assertEqual(data["snapshot_bytes"], LINEAR + len(pages) * PAGE)
        driver = (ROOT / "A05Pkg/Drivers/A05Dxe/Verify.c").read_text()
        for crc in data["crc32"].values():
            self.assertIn(f"0x{crc.upper()}U", driver)

    def test_sparse_window_rejects_holes_and_truncated_data(self):
        prefix = (HEADER.pack(0xed26ff3a, 1, 0, 28, 12, PAGE, 2252800, 140, 0) +
                  CHUNK.pack(RAW, 0, 1, 12 + PAGE) + bytes(PAGE) +
                  CHUNK.pack(RAW, 0, 66, 12 + 66 * PAGE) + bytes(PAGE * 66) +
                  CHUNK.pack(SKIP, 0, 189, 12))
        for kind, reserved, length, total in ((SKIP, 0, 16384, 12), (0xcac2, 0, 16384, 16),
                                              (RAW, 0, 0xffffffff, 12), (RAW, 1, 16384, 12 + 2**26),
                                              (RAW, 0, 16384, 12 + 2**26 - 1)):
            with self.subTest(kind=kind, length=length), self.assertRaisesRegex(ValueError, "sparse chunk"):
                sample(BytesIO(prefix + CHUNK.pack(kind, reserved, length, total)))
        with self.assertRaisesRegex(ValueError, "Truncated"):
            sample(BytesIO(prefix + CHUNK.pack(RAW, 0, 16384, 12 + 2**26) + b"x"))
        with self.assertRaisesRegex(ValueError, "geometry"):
            sample(BytesIO(prefix[:12] + struct.pack("<I", 512) + prefix[16:]))
        single = CHUNK.pack(RAW, 0, 1, 12 + PAGE) + b"x" * PAGE
        self.assertEqual(chunk(BytesIO(single), RAW, 1), b"x" * PAGE)

    def test_refuse_unexpected_sources(self):
        for path in (Path(__file__), ROOT):
            with self.assertRaises(ValueError):
                load_sample(path)
        with self.assertRaises(ValueError):
            report(bytes(17 * 2**20))
