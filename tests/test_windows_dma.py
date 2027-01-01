"""Replay descriptor reads, verify the isolation guard and the sampled counters."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

from summarize_windows_msdc import collect, dma_delta, validate
from test_windows_msdc import SRC, ROOT
from test_windows_msdc_trace import synthetic

FLAGS = ["-std=c17", "-O2", "-Wall", "-Wextra", "-Werror", "-DA05_DMA_REPLAY", "-DA05_LAB_DMA"]
EXPECTED = "read-dma ok=768 faults=866 mutations=768 checks=82830645"


def compiler(case):
    cmd = shlex.split(os.getenv("A05_CC", "cc"))
    if not shutil.which(cmd[0]) and "A05_CC" not in os.environ:
        case.skipTest("Set A05_CC to a C17 compiler")
    return cmd + FLAGS + ["-I", SRC]


class DescriptorTests(unittest.TestCase):
    def test_dxe_builder(self):
        cc = compiler(self)
        run = shlex.split(os.getenv("A05_RUNNER", ""))
        src = (ROOT / "A05Pkg/Drivers/A05Dxe/MsdcDma.c").read_text()
        poses = (
            ("#define MAX_REQUEST", "#define DESC_CONTROL"),
            ("typedef struct {", "STATIC UINT8        *Receive;"),
            ("STATIC\nVOID\nDescribe (", "#ifdef A05_MSDC_VERIFY\nSTATIC\nVOID\nPrepareTemplates ("),
        )
        chunks = []
        for start, end in poses:
            first = src.index(start)
            chunks.append(src[first : src.index(end, first)])
        include = "\n".join(chunks)
        self.assertNotIn("Mmio", include)
        self.assertIn("FillList (", include)
        with tempfile.TemporaryDirectory() as td:
            build = Path(td)
            (build / "DxeDescriptorBuilder.inc").write_text(include)
            exe = build / ("compare.exe" if os.name == "nt" else "compare")
            subprocess.run(
                [
                    *cc,
                    "-DA05_LAB_COW",
                    "-DA05_LAB_TIMING",
                    "-I",
                    build,
                    ROOT / "tests/CompareMsdcDma.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            out = subprocess.check_output([*run, exe], text=True)
            self.assertIn("agree for 128 lengths", out)

    def test_replay(self):
        cc = compiler(self)
        runner = shlex.split(os.getenv("A05_RUNNER", ""))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / ("replay.exe" if os.name == "nt" else "replay")
            subprocess.run(
                [
                    *cc,
                    "-DA05_LAB_COW",
                    "-DA05_LAB_TIMING",
                    SRC / "Msdc.c",
                    SRC / "Scsi.c",
                    ROOT / "tests/ReplayWindowsDma.c",
                    "-o",
                    path,
                ],
                check=True,
            )
            proc = subprocess.run([*runner, path], check=True, stdout=subprocess.PIPE, text=True)
            self.assertEqual(proc.stdout.strip(), EXPECTED)

    def test_requires_opt_in(self):
        cc = compiler(self)
        for flags in ([], ["-DA05_LAB_COW"], ["-DA05_LAB_TIMING"]):
            with self.subTest(flags=flags):
                p = subprocess.run([*cc, *flags, "-fsyntax-only", SRC / "Msdc.c"], capture_output=True)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(b"requires the timed virtual overlay", p.stderr)

    def test_counters(self):
        for n, dual, size in [(0, 0, 0), (1, 0, 512), (1, 0, 32768), (1, 1, 33280), (3, 2, 163840)]:
            dma_delta(n, dual, size)
        for triple in [
            (1, 0, 513),
            (2, 1, 33280),
            (2, 1, 98816),
            (1, 2, 65536),
            (1, -1, 512),
            (-1, 0, 0),
        ]:
            with self.subTest(triple=triple), self.assertRaises(ValueError):
                dma_delta(*triple)

    def test_log_pairing(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            path, text = synthetic(folder)
            with self.assertRaises(ValueError):
                collect(folder, expect_dma=True)
            trace = ""
            for index, line in enumerate(text.splitlines()):
                n = int(index > 3)
                trace += f"READDMA {line.split()[1]} starts={n} dual=0 bytes={512 * n} phase=0\n{line}\n"
            path.write_text(trace)
            good = collect(folder, expect_dma=True)
            self.assertEqual(good["read_dma"], dict(starts=1, dual=0, bytes=512, phase=0))
            for field, value in (
                ("dual", 1),
                ("starts", 0),
                ("bytes", 0),
                ("phase", False),
                ("addr", 1),
            ):
                bad = json.loads(json.dumps(good))
                bad["read_dma"][field] = value
                with self.subTest(name=field), self.assertRaises(ValueError):
                    validate(bad)
            for bad in (
                trace.replace("READDMA event=04280100", "READDMA event=04280101"),
                trace.replace("starts=0", "starts=1", 1),
                trace.replace("phase=0", "phase=8"),
                trace.replace("bytes=512", "bytes=32768"),
                trace.replace("dual=0 bytes=512", "dual=1 bytes=512"),
                trace + "READDMA error",
                trace[trace.index("COW ") :],
            ):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    collect(folder)


if __name__ == "__main__":
    unittest.main()
