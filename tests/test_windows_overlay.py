"""Generate tiny sparse LABM0002 layers and test the offline integrity gates."""

import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from zlib import crc32

from test_windows_msdc import fixture, ROOT

sys.path.insert(0, str(ROOT / "tools"))
import check_windows_overlay as lab  # noqa: E402


def edges(change=None):
    g = fixture(overlay=True)
    table = g[1024 : 34 * 512]
    for i, name in enumerate(("EFI System", "Microsoft reserved", "Windows")):
        label = name.encode("utf-16le")
        pos = i * 128 + 56
        table[pos : pos + len(label)] = label
    if change is not None:
        table[change] ^= 1
    for offset in (1024, 34 * 512):
        g[offset : offset + len(table)] = table
    for offset in (512, len(g) - 512):
        struct.pack_into("<I", g, offset + 88, crc32(table))
        struct.pack_into("<I", g, offset + 16, 0)
        struct.pack_into("<I", g, offset + 16, crc32(g[offset : offset + 92]))
    return g[: 34 * 512], g[34 * 512 :]


def vbr():
    b = bytearray(512)
    struct.pack_into("<8sHB", b, 3, b"NTFS    ", 512, 8)
    struct.pack_into("<Q", b, 40, 50331647)
    b[-2:] = b"\x55\xaa"
    return b


def extent(start, end, depth, zero=False):
    return dict(start=start, length=end - start, depth=depth, zero=zero)


class Structures(unittest.TestCase):
    def test_tables(self):
        head, tail = edges()
        lab.check_gpt(head, tail)
        for i in (0, 16, 32, 40, 48, 56, 127, 128, 256, 384, 16383):
            # Each modified table has two matching copies and *correct* CRCs.
            with self.subTest(field=i), self.assertRaises(ValueError):
                lab.check_gpt(*edges(i))
        for side, data in enumerate((head, tail)):
            for i in (0, 16, 448, 450, 454, 510, 512, 528, 600, 1024, len(data) - 1):
                if side == 0 and i < 446:
                    continue
                if side == 0 and i == 448:
                    continue
                pair = [head.copy(), tail.copy()]
                pair[side][i] ^= 1
                with self.subTest(side=side, index=i), self.assertRaises(ValueError):
                    lab.check_gpt(*pair)
        with self.assertRaises(ValueError):
            lab.check_gpt(head, tail[:-1])

    def test_vbr_and_marks(self):
        a = vbr()
        lab.check_ntfs(a, a)
        for i in (3, 11, 13, 40, 510):
            b = a.copy()
            b[i] ^= 1
            with self.assertRaises(ValueError):
                lab.check_ntfs(a, b)
            with self.assertRaises(ValueError):
                lab.check_ntfs(b, b)
        first = bytearray(b"\xa5" * 4096 + bytes(61440))
        last = bytearray(bytes(61440) + b"\x5a" * 4096)
        lab.markers(first, last)
        for data in first, last:
            for i in (0, 4095, 4096, 61439, 61440, 65535):
                data[i] ^= 1
                with self.assertRaises(ValueError):
                    lab.markers(first, last)
                data[i] ^= 1

    def test_map(self):
        c, a, b = lab.CLUSTER, lab.GAP_START, lab.GAP_END
        points = [
            0,
            lab.MIB,
            2 * lab.MIB,
            261 * lab.MIB,
            277 * lab.MIB,
            278 * lab.MIB,
            a,
            a + c,
            b - c,
            b,
            lab.SIZE,
        ]
        levels = [2, 0, 2, 2, 0, 1, 2, 2, 2, 2]
        rows = [extent(x, y, d, i == 7) for i, (x, y, d) in enumerate(zip(points, points[1:], levels))]
        valid = lab.coverage(rows, 2)
        self.assertEqual(valid, dict(esp_bytes=lab.MIB, ntfs_bytes=lab.MIB, other_bytes=0))
        for index in (0, 3, 6, 7, 8, 9):
            for level in (0, 1):
                bad = rows.copy()
                bad[index] = dict(rows[index], depth=level, zero=True)
                with self.assertRaises(ValueError):
                    lab.coverage(bad, 2)
        for attrs in (
            {"zero": 1},
            {"zero": False},
            {"start": a},
            {"start": a + c + 1},
            {"length": 0},
            {"length": b - a},
            {"depth": True},
            {"depth": 3},
        ):
            bad = rows.copy()
            bad[7] = dict(rows[7], **attrs)
            with self.assertRaises(ValueError):
                lab.coverage(bad, 2)
        for broken in (rows[:-1], rows[1:], rows + rows, [], rows[:3] + rows[4:]):
            with self.assertRaises(ValueError):
                lab.coverage(broken, 2)

    def test_input_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp).resolve() / "base.qcow2"
            f.write_bytes(bytes(lab.CLUSTER))
            lab.stamp(f)
            with self.assertRaises(ValueError):
                lab.check_container(f, None)
            with self.assertRaises(ValueError):
                lab.audit(f, f, f, "0" * 64, "1" * 64)
            if os.name == "posix":
                link = f.with_name("other.qcow2")
                link.symlink_to(f)
                with self.assertRaises(ValueError):
                    lab.stamp(link)
                link.unlink()
                os.link(f, link)
                with self.assertRaises(ValueError):
                    lab.stamp(f)
        for start, n in ((-1, 512), (0, 0), (1, 512), (512, 513), (0, 17 * lab.MIB), (lab.SIZE, 512)):
            with self.assertRaises(ValueError):
                lab.data_at(None, start, n)


@unittest.skipUnless(
    os.name == "posix" and shutil.which("qemu-img") and shutil.which("qemu-io"), "Needs QEMU utils"
)
class ClosedDisk(unittest.TestCase):
    def test_layers(self):
        with tempfile.TemporaryDirectory(prefix="a05 audit ") as tmp:
            work = Path(tmp).resolve()
            base, prep, disk = (work / f"{n}.qcow2" for n in ("base", "prepared", "test-cow"))

            def run(*args):
                subprocess.run(args, check=True, cwd=work, capture_output=True)

            def put(img, offset, data):
                (work / "chunk").write_bytes(data)
                run("qemu-io", "-f", "qcow2", "-c", f"write -qs chunk {offset} {len(data)}", img)

            run("qemu-img", "create", "-q", "-f", "qcow2", base, str(lab.SIZE))
            h, t = edges()
            put(base, 0, h)
            put(base, lab.SIZE - len(t), t)
            put(base, lab.NTFS_FIRST, vbr())
            put(base, lab.GAP_START - 512, vbr())
            put(base, lab.GAP_START, b"\xa5" * 4096)
            put(base, lab.GAP_END - 4096, b"\x5a" * 4096)
            for parent, img in ((base, prep), (prep, disk)):
                run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", parent, img)
                put(img, lab.MIB + 512, b"\x08" * 512)
                put(img, lab.NTFS_FIRST + lab.MIB, b"\x31" * 512)
            digests = [lab.digest(p) for p in (base, prep, disk)]
            report = lab.audit(base, prep, disk, *digests[:2])
            self.assertEqual(report["cow_sha256"], digests[2])
            self.assertEqual(report["gap"]["mib"], 34786)
            for name in ("sourced_from_preparation", "sourced_from_active_overlay"):
                self.assertEqual(report[name], dict(esp_bytes=65536, ntfs_bytes=65536, other_bytes=0))
            self.assertNotIn(tmp, json.dumps(report))
            self.assertEqual(digests, [lab.digest(p) for p in (base, prep, disk)])
            with self.assertRaises(ValueError):
                lab.audit(base, prep, disk, "0" * 64, digests[1])
            with self.assertRaises(ValueError):
                lab.audit(base, disk, prep, *digests[:2])
            # Replacing the MSR with identical zero bytes must still be detected.
            put(disk, 261 * lab.MIB, bytes(512))
            with self.assertRaisesRegex(ValueError, "outside"):
                lab.audit(base, prep, disk, *digests[:2])


if __name__ == "__main__":
    unittest.main()
