"""Host-side consistency checks, independent of QEMU and firmware files."""

import unittest

from memory_report import HEADER, PAGE, POOL, RECORD, REPORT_BYTES, check_map

BASE = 0x6A000000
BANKS = (20, 3807629312)
PAGES = POOL // PAGE


def report(bank_count=20, free=PAGES - 1, page=BASE, offset=PAGE, kind=7, pages=PAGES - 1):
    data = bytearray(REPORT_BYTES)
    HEADER.pack_into(data, 0, b"A05MEM01", bank_count, BANKS[1], BASE, POOL, 2, free, free, page)
    # The order of descriptors in GetMemoryMap is not significant.
    RECORD.pack_into(data, HEADER.size, BASE + offset, pages, kind)
    RECORD.pack_into(data, HEADER.size + RECORD.size, BASE, 1, 2)
    return data


class MemoryReportTest(unittest.TestCase):
    def test_valid(self):
        self.assertIn("16383 conventional", check_map(report(), BANKS, BASE + POOL))

    def test_bad_reports(self):
        for name, value in (
            ("truncated", report()[:-1]), ("wrong bank count", report(bank_count=19)),
            ("wrong total", report(free=16)), ("misplaced page", report(page=BASE + PAGE)),
            ("unaligned page", report(page=BASE + 1)), ("gap", report(offset=2 * PAGE)),
            ("overlap", report(offset=0)), ("past pool", report(pages=PAGES)),
            ("no free pages", report(kind=2)), ("incomplete map", report(pages=3)),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_map(value, BANKS, BASE + POOL)


if __name__ == "__main__":
    unittest.main()
