"""Check that QEMU write reports describe the same plan as the short Android test."""

import json
from pathlib import Path
import unittest

from check_ram_write import expected_rows
from ram_write_plan import write_plan

RESULTS = Path(__file__).resolve().parents[1] / "docs/results"


class RamWrite(unittest.TestCase):
    def test_nine_rows_match_one_ui(self):
        plan, crc = write_plan()
        saved = json.loads((RESULTS / "qemu-ram-write.json").read_text(encoding="utf-8"))
        android = json.loads((RESULTS / "android-emmc-write.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["hardware_test"])
        self.assertEqual((saved["profile"], saved["disks"]), ("qemu-shell", 0))
        self.assertEqual(saved["rows"], [line.decode() for line in expected_rows(plan)])
        self.assertEqual(saved["window_crc32"], f"{crc:08X}")
        self.assertEqual([r[:3] for r in plan],
                         [[s["round"], s["size"], s["count"]] for s in android["samples"]])
        self.assertEqual(len({r[3] for r in plan}), 3)
        self.assertEqual(len({r[4] for r in plan}), 9)
        self.assertEqual(saved["requests_per_test"], sum(n for _, _, n, _, _ in plan))
        self.assertEqual(saved["verified_bytes_per_success"], android["verified_bytes"])
        self.assertEqual(saved["flushes_per_success"], len(plan))
        self.assertEqual(saved["fault"], dict(request=1200, byte_in_request=2048,
                                              error="EFI_CRC_ERROR", success_marker=False))
        self.assertTrue(saved["maps_equal_to_control"])
        self.assertEqual(saved["control_boots"], saved["runs"])
        self.assertEqual(saved["runs"], len(saved["trees"]) * len(saved["levels"]) *
                         len(saved["firmware_sha256"]) * len(saved["ram_shapes"]))
