"""Independently corrupt post-exit structures without launching an emulator."""

import struct
import unittest
import zlib

from exit_report import DESCRIPTOR, RUNTIME, descriptors, table_crc


class ExitReportTest(unittest.TestCase):
    def test_table(self):
        data = bytearray(120)
        struct.pack_into("<8sIIII", data, 0, b"IBI SYST", 0x20046, 120, 0, 0)
        struct.pack_into("<I", data, 16, zlib.crc32(data))
        table_crc(data, b"IBI SYST")
        for offset in (0, 8, 12, 16, 20, 96, 119):
            broken = data.copy()
            broken[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                table_crc(broken, b"IBI SYST")

    def test_descriptor_stride_and_reservations(self):
        def record(kind, start, attr):
            return DESCRIPTOR.pack(kind, start, 0, 1, attr) + bytes(8)

        available = record(7, 0x40001000, 8)
        code = record(5, 0x40002000, 8 | RUNTIME)
        reserved = record(0, 0x40000000, 0)
        expected = [(0x40000000, 0x40001000, True), (0x40001000, 0x40003000, False)]
        data = code + reserved + available
        self.assertEqual(len(descriptors(data, 48, expected)), 3)
        for bad in (data[:-1], data + available, code + available, code + reserved + reserved,
                    record(5, 0x40002000, 8) + reserved + available,
                    code + reserved + record(7, 0x40001000, 8 | RUNTIME)):
            with self.assertRaises(ValueError):
                descriptors(bad, 48, expected)
        for size in (0, 36, 40, 47, 49, 4096):
            with self.assertRaises(ValueError):
                descriptors(data, size, expected)


if __name__ == "__main__":
    unittest.main()
