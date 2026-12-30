"""Check the published band positions and the narrow scope of code comparisons."""

import json
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_dxe_code import compare, text_info
from check_dxe_photo import check_column, summary, white_runs
from check_lk_pitch import analyze, predict
from inspect_fd import MINIMAL


def load(name):
    return json.loads((ROOT / "docs" / "results" / f"a05-dxe-{name}.json").read_text(encoding="utf-8"))


class BandTests(unittest.TestCase):
    def test_lk_pitch(self):
        saved = json.loads(
            (ROOT / "docs/results/a05-lk-pitch.json").read_text(encoding="utf-8"))
        self.assertEqual(analyze(saved["observed_x_px"]), saved)
        self.assertEqual(saved["best"]["pitch_pixels"], 736)
        self.assertEqual(saved["best"]["within_20px"], 11)
        with self.assertRaises(ValueError):
            analyze([1100] * 11)
        with self.assertRaises(ValueError):
            analyze(saved["observed_x_px"][:-1])
        self.assertEqual(predict(1, 736), 1102)

    def test_runs(self):
        light, dark = (255, 230, 200), (255, 250, 199)
        self.assertEqual(white_runs([light] * 3 + [dark] + [light] * 5, 20), [[24, 29]])
        self.assertEqual(white_runs([light] * 5 + [dark] * 2, 20), [[20, 25]])

    def test_observation(self):
        saved = load("bands")
        actual = summary(saved["samples"], *saved["y_range"])
        self.assertEqual(actual, saved["result"])
        self.assertEqual(actual["median_start_distances_px"], [170, 87, 88, 44, 44, 45])

    def test_reject_wrong_shapes(self):
        bands = [[a, a + b] for a, b in zip([20, 100, 140, 180, 200, 220, 240],
                                              [40, 20, 20, 10, 10, 10, 10])]
        self.assertEqual(check_column(bands, 0, 300)[1], 20)
        for bad in (bands[:-1], bands + [[260, 270]], [[0, 40]] + bands[1:],
                    [[a, a + 10] for a in range(20, 160, 20)],
                    bands[:-1] + [[240, 259]], bands[1:] + [[260, 270]]):
            with self.assertRaises(ValueError):
                check_column(bad, 0, 300)
        with self.assertRaises(ValueError):
            summary([{"x": 2, "runs": bands}] * 3, 0, 300)


class SectionTests(unittest.TestCase):
    def test_text_vs_full_fd(self):
        record = load("code")
        self.assertEqual(list(record["text_sections"]), ["A05Sec", *MINIMAL])
        self.assertTrue(compare(record, record))
        self.assertFalse(compare(record, dict(record, fd_sha256="0" * 64)))
        for field in ("profile", "sec_entry", "text_sections"):
            with self.assertRaises(ValueError):
                compare(record, dict(record, **{field: None}))

    def test_te_and_pe_offsets(self):
        for te in (False, True):
            data = bytearray(2048)
            if te:
                table, shift = 40, 352
                data[4] = 1
                struct.pack_into("<H", data, 6, 40 + shift)
            else:
                table, shift = 64 + 24 + 240, 0
                struct.pack_into("<I", data, 60, 64)
                struct.pack_into("<H", data, 70, 1)
                struct.pack_into("<H", data, 84, 240)
            struct.pack_into("<8s4I12xI", data, table, b".text", 32, 1024, 32, 1024, 0x60000020)
            before = text_info(data, te)
            data[1024 - shift] ^= 1
            self.assertNotEqual(before, text_info(data, te))
            with self.assertRaises(ValueError):
                text_info(data[:1024 - shift + 31], te)
            data[table] = 0
            with self.assertRaises(ValueError):
                text_info(data, te)
