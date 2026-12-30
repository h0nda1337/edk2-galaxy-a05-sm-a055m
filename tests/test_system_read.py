"""Recheck the unprivileged One UI control without firmware or a phone."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from android_read_report import short_reference, summarize as f2fs_report
from system_read_report import SAMPLES, mapping, snapshot, summarize, system_sample


class SystemRead(unittest.TestCase):
    def setUp(self):
        self.raw = [json.loads(s) for s in SAMPLES.read_text().splitlines()]

    def test_three_complete_rounds(self):
        out = summarize(self.raw)
        self.assertEqual(out, json.loads(SAMPLES.with_suffix(".json").read_text()))
        self.assertEqual(out["verified_timed_bytes"], 99 * 2**20)
        self.assertEqual(sum(len(s["ns"]) for s in self.raw), 1200)
        self.assertEqual(out["window_first_lba_factory"], 7563264)
        self.assertEqual(mapping(), [85, 64, 20, 43, 44])
        self.assertEqual([s["super"][0] for s in self.raw], [32, 128, 256] * 3)
        self.assertEqual([s["system"][0] for s in self.raw], [16, 128, 256] * 3)
        for i in (0, 3, 6):
            self.assertEqual(out["samples"][i]["p95_ns"], max(self.raw[i]["ns"]))

    def test_control_stays_separate(self):
        self.assertIs(summarize(self.raw)["goal_reference"], False)
        self.assertEqual(short_reference("read")[0]["MB_s"], 289.478)
        with self.assertRaises(ValueError):
            f2fs_report(self.raw, candidate=True)

    def test_reject_ambiguous_measurements(self):
        with self.assertRaises(ValueError):
            summarize(self.raw[:-1])
        for key, value in (("size", 4096), ("round", True), ("round", 2), ("wall_ns", 1),
                           ("crc32", "d9c49855"), ("ns", [3] * 15), ("ns", [True] * 16),
                           ("ns", [0] * 16), ("ns", [-4] * 16), ("system", [15, 32768, 0, 0]),
                           ("super", [32, 32767, 0, 0]), ("super", [32, 32769, 0, 0]),
                           ("system", [16, 32768, 0, 1]), ("super", [32, 32768, 1, 0]),
                           ("super", [0, 32768, 0, 0]), ("super", [32, 32768, 0, False]),
                           ("extra", 1)):
            bad = deepcopy(self.raw)
            bad[0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                summarize(bad)

    def test_reject_wrong_image(self):
        with self.assertRaises(ValueError):
            snapshot(bytes(17 * 2**20))
        with self.assertRaises(ValueError):
            system_sample(SAMPLES)


if __name__ == "__main__":
    unittest.main()
