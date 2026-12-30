"""No Android device required. Reject partial, cached or inconsistent baselines."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from android_read_report import summarize


class StorageReference(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "docs/results/android-storage.json").read_text(encoding="utf-8"))

    def test_median_of_three_rounds(self):
        results = summarize(self.data["samples"])
        self.assertEqual(results, self.data["median_of_rounds"])
        self.assertEqual(results[0]["MiB_s"], 272.306)
        self.assertEqual(results[2]["p50_ns"], 166769)

    def test_invalid_reference(self):
        original = self.data["samples"]
        for rows in (original[1:], original * 2, original[::-1]):
            with self.assertRaises(ValueError):
                summarize(rows)
        for changes in ({"size": 4096}, {"p95_ns": 1}, {"read_ns": 1}, {"round": True},
                        {"resident_pages_before_after": [0, 1]}, {"extra": "unexpected"}):
            with self.assertRaises(ValueError):
                summarize([dict(original[0], **changes), *original[1:]])

    def test_candidate_reference(self):
        saved = json.loads((ROOT / "docs/results/android-emmc-read.json").read_text(encoding="utf-8"))
        results = summarize(saved["samples"], candidate=True)
        self.assertEqual(results, saved["median_of_rounds"])
        self.assertEqual(results[0]["MB_s"], 289.478)
        self.assertEqual(results[2]["p50_ns"], 175154)
        self.assertEqual(results[2]["p95_ns"], 232000)
        self.assertEqual(saved["seed_per_round"], 8191)
        self.assertEqual(saved["untimed_reference_bytes_per_round"], 4096)
        self.assertEqual([s["count"] for s in saved["samples"]], [16, 128, 256] * 3)
        with self.assertRaises(ValueError):
            summarize(saved["samples"])
        with self.assertRaises(ValueError):
            summarize(self.data["samples"], candidate=True)

    def test_candidate_writes(self):
        data = json.loads((ROOT / "docs/results/android-emmc-write.json").read_text(encoding="utf-8"))
        samples = data["samples"]
        results = summarize(samples, candidate=True, writes=True)
        self.assertEqual(results, data["median_of_rounds"])
        self.assertEqual([row["MB_s"] for row in results], [217.273, 180.378, 34.568])
        self.assertEqual([row["MB_s_with_sync"] for row in results], [217.227, 180.35, 34.552])
        self.assertEqual([row["p95_ns"] for row in results], [6015077, 689923, 140231])
        self.assertEqual(sum(s["verified_bytes"] for s in samples), data["verified_bytes"])
        self.assertEqual(data["verified_bytes"], 99 * 1024**2)
        with self.assertRaises(ValueError):
            summarize(samples, candidate=True)
        with self.assertRaises(ValueError):
            summarize(samples, writes=True)
        for change in ({"verified_bytes": 1}, {"fdatasync_ns": 0}, {"write_ns": 1},
                       {"resident_pages_before_after": [False, 0]},
                       {"p95_ns": samples[0]["p95_ns"] - 1}, {"read_ns": samples[0]["write_ns"]},
                       {"write_ns": samples[0]["min_ns"] * samples[0]["count"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                summarize([dict(samples[0], **change), *samples[1:]], candidate=True, writes=True)
