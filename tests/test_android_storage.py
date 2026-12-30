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
