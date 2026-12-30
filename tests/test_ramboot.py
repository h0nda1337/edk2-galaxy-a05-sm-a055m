"""Small independent inputs for the QEMU-only RAM source and handoff checks."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_phone_linux as boot
from linux_output import check_output
from qemu_signals import INITRD_COPIED, LINUX, LINUX_EXIT, LINUX_START, RAM_BOOT
from test_linux_output import BANKS, BLOCKED, LOGS, fixture


class RamBootTest(unittest.TestCase):
    def test_protocol_marker(self):
        self.assertNotIn(INITRD_COPIED, LINUX)
        self.assertEqual(RAM_BOOT[-3:], (LINUX_START, INITRD_COPIED, LINUX_EXIT))
        self.assertEqual(RAM_BOOT[:-2], LINUX[:-1])
        self.assertIsNotNone(INITRD_COPIED.search(b"0x4010: d2940ddf\n0x4014: f2b803df"))

    def test_source_and_efi_totals_must_match_profile(self):
        ram = fixture().replace(b"Loading the AArch64 EFI kernel from QEMU.",
                                b"EFI kernel in RAM, LK initrd at 0x47c80000.")
        ram = ram.replace(b"3935 reserved", b"12085 reserved").replace(b"3702648", b"3670048")
        blocked = BLOCKED + 8150 * 4096
        result = check_output(ram, 2, BANKS, blocked, LOGS, ramboot=True)
        self.assertEqual(result["linux_total_kib"], 3670048)
        for data, amount, flag in ((ram, blocked, False), (ram, BLOCKED, True),
                                   (fixture(), BLOCKED, True), (fixture(), blocked, False)):
            with self.subTest(amount=amount, ramboot=flag), self.assertRaises(ValueError):
                check_output(data, 2, BANKS, amount, LOGS, ramboot=flag)

    def test_readback(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            sources = ((boot.STAGING, path / "kernel"), (boot.LK_INITRD, path / "initrd"))
            images = {boot.STAGING: b"sample kernel", boot.LK_INITRD: b"sample initrd"}
            for addr, source in sources:
                source.write_bytes(images[addr])
            regions = [(addr, addr + 4096, True) for addr in images]

            def command(name, args):
                self.assertEqual(name, "pmemsave")
                self.assertEqual(args["size"], len(images[args["val"]]))
                Path(args["filename"]).write_bytes(images[args["val"]])

            def verify(spans):
                boot.verify_sources(command, path / "test", sources, spans)

            with patch.object(boot, "IMAGE_HASH", hashlib.sha256(images[boot.STAGING]).hexdigest()), \
                 patch.object(boot, "INITRD_HASH", hashlib.sha256(images[boot.LK_INITRD]).hexdigest()):
                verify(regions)
                self.assertFalse((path / "test.source").exists())
                for i, addr in enumerate(images):
                    for alternate in ((addr, addr + 4096, False), (addr, addr + 1, True)):
                        bad = regions.copy()
                        bad[i] = alternate
                        with self.assertRaisesRegex(ValueError, "not reserved"):
                            verify(bad)
                    saved = images[addr]
                    images[addr] = b"!" + saved[1:]
                    with self.assertRaisesRegex(ValueError, "modified"):
                        verify(regions)
                    images[addr] = saved


if __name__ == "__main__":
    unittest.main()
