"""Exercise the host RAM checker with synthetic spans and handoff records."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from check_phone_ram import (BASE, FB_SIZE, FIXTURES, MAILBOX, MASK, PAGE, SIZE, START,
                             WORD, mailbox, protected_spans, spans, write_word)


class SweepTest(unittest.TestCase):
    def test_free_addresses(self):
        records = [(0x100000000, 0x100001000, 7), (START, START + PAGE, 7),
                   (START + PAGE, START + 2 * PAGE, 0), (BASE, BASE + PAGE, 6)]
        free, count, high = spans(records)
        self.assertEqual((count, high), (8192, 4096))
        self.assertEqual(free[0], (START, START + PAGE))
        self.assertEqual(spans([(0xfffff000, 0x100002000, 7)])[1:], (12288, 8192))
        for bad in (records[1:], records[:1], records * 2,
                    records + [(START - PAGE, START, 7)], records + [(BASE, BASE + 1, 7)],
                    records + [(START + SIZE, START + SIZE + PAGE, 7)]):
            with self.assertRaises(ValueError):
                spans(bad)

    def test_excluded_and_absent_are_both_protected(self):
        end = START + SIZE
        left = (START + PAGE, BASE, False)
        right = (BASE + FB_SIZE, end - PAGE, False)
        expected = [(START, START + PAGE), (end - PAGE, end)]
        self.assertEqual(protected_spans([left, right]), expected)
        self.assertEqual(protected_spans([left, right, (*expected[0], True)]), expected)
        with self.assertRaises(ValueError):
            protected_spans([(START, end, False)])

    @unittest.skipUnless(sys.platform == "linux", "Linux shared-memory host")
    def test_mailbox(self):
        with tempfile.TemporaryFile() as ram:
            ram.seek(PAGE - MAILBOX.size)
            ram.write(MAILBOX.pack(b"A05RW001", 1, 0, 0, 0, 0, 0, 0))
            ram.flush()
            fd = ram.fileno()
            offset, fields = mailbox(fd, START, 1, 0)
            self.assertFalse(any(fields))
            write_word(fd, offset + 16, 1)
            self.assertEqual(mailbox(fd, START, 1, 1)[1], fields)
            for bad in (START - PAGE, START + 1, START + PAGE, START + SIZE):
                with self.assertRaises(ValueError):
                    mailbox(fd, bad, 1, 1)
            with self.assertRaises(ValueError):
                mailbox(fd, START, 1, 0)
            for invalid in (-8, 1, SIZE):
                with self.assertRaises(ValueError):
                    write_word(fd, invalid, 0)

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("cc") and Path("/dev/shm").is_dir(),
                         "Linux and a native C compiler required")
    def test_independent_comparison(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory(dir="/dev/shm") as shared:
            host = Path(folder) / "check"
            path = Path(shared) / "ram"
            subprocess.run(["cc", "-std=c11", "-O2", FIXTURES / "read-guest-ram.c", "-o", host], check=True)

            def verify(phase, ranges, expected):
                result = subprocess.run([host, path, phase], input=ranges, text=True, capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    self.assertEqual(result.stdout, "8192\n")
                elif expected == 1:
                    self.assertIn("0x100000ff8", result.stderr)

            with path.open("x+b") as ram:
                ram.truncate(SIZE)  # Sparse. Only two 4 KiB pages are backed.
                low = "40000000 40001000\n"
                high = "100000000 100001000\n"
                for phase, extra in (("first", 0), ("inverse", (1 << 64) - 1)):
                    for base in (START, 1 << 32):
                        ram.seek(base - START)
                        ram.write(b"".join(WORD.pack(addr ^ MASK ^ extra)
                                           for addr in range(base, base + PAGE, 8)))
                    ram.flush()
                    verify(phase, low + high, 0)
                    verify(phase, low + low, 2)
                    write_word(ram.fileno(), 0x100000ff8 - START, 0)
                    verify(phase, low + high, 1)


if __name__ == "__main__":
    unittest.main()
