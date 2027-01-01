"""Rebuild the timing oracle and match the two documented QEMU builds."""

from collections import Counter
from hashlib import sha256
import itertools
import json
import unittest

import check_msdc_timing_replay as reg
from check_msdc_timing import operand
from package_boot_v4 import NATIVE_PROFILES


class TimingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = reg.words()
        cls.rows = list(reg.expected_frames(0, cls.board))

    def test_board_fields(self):
        for name in ["a05-hs200-board.json", "a05-hs400-board.json"]:
            prior = json.loads(reg.STOCK.with_name(name).read_bytes())
            self.assertEqual(self.board["dtb_sha256"], prior["dtb_sha256"])
            if "module_sha256" in prior:
                self.assertEqual(self.board["module_sha256"], prior["module_sha256"])
                for key, value in self.board["hs200_top"].items():
                    self.assertEqual(prior[key]["field_mask"], value)
        op = {12: "mov w8, #0x400000"}
        self.assertEqual(operand(op, 12, "mov w8, "), 1 << 22)
        for text in ("mov w8, w0", "mov w8, #02 extra", "mov w9, #0x400000"):
            with self.assertRaises(ValueError):
                operand({12: text}, 12, "mov w8, ")

    def test_understood_clock_model(self):
        self.assertNotIn("qemu-shell", NATIVE_PROFILES)
        path = [r for r in self.rows if not r[3]]
        self.assertEqual([row[0] for row in path], [9] + [1] * 8 + [10])
        self.assertEqual(
            [row[8] for row in path],
            [
                0x0220019B,
                0x0200029B,
                0x0200029B,
                0x0200009B,
                0x0200029B,
                0x0220019B,
                0x0270009B,
                0x0230019B,
                0x0220019B,
                0x02200199,
            ],
        )
        for _, mode, hz, _, _, _, _, gated, cfg, *_ in path:
            self.assertEqual(gated, cfg & ~0x82)
            ckmod, ckdiv = (cfg >> 20) & 3, (cfg >> 8) & 4095
            if ckmod == 0:
                divisor = 4 * ckdiv if ckdiv else 2
                self.assertIn(mode, (reg.SDR, reg.HS200))
            else:
                self.assertIn((ckmod, mode), ((2, reg.DDR), (3, reg.HS400)))
                divisor = 2 if cfg & 1 << 22 else 8 * ckdiv
            den = 65536 * divisor
            self.assertEqual(hz, (26_000_000 * 967916 + den - 1) // den)
        self.assertEqual(self.rows[0][9:], self.rows[-1][9:])

    def test_switch_scope_and_data(self):
        self.assertEqual(len(self.rows), 529)
        changes = [x for x in self.rows if x[3] & 63 == 6]
        self.assertEqual(
            [x[4] for x in changes], [0x3B70201, 0x3B90201, 0x3B90101, 0x3B70601, 0x3B90301, 0x3B90101]
        )
        self.assertEqual({(x[3], x[5], x[6]) for x in changes}, {(0x386, 0, 100000)})
        for f in self.rows:
            raw = f[3]
            self.assertFalse(raw & 1 << 13)
            self.assertIn(raw & 63, (0, 6, 8, 13, 18, 21))
        self.assertEqual(
            [(f[3], f[4], f[5]) for f in self.rows if f[0] == reg.PAGE], [(0x22001092, 1490944, 8)] * 3
        )
        tune = [x for x in self.rows if x[0] == 7]
        self.assertEqual(len(tune), 392)
        self.assertEqual(len([x for x in self.rows if x[0] == 8]), 104)
        self.assertEqual({(x[3], x[4], x[5]) for x in tune}, {(0x800895, 0, 1)})
        self.assertEqual(
            {(x[9] >> 1 & 1, x[10] >> 3 & 1, x[11] >> 25 & 1) for x in tune}, {(0, 0, 0), (1, 1, 1)}
        )
        self.assertEqual({x[12] & 4095 for x in tune}, {x[13] >> 2 & 4095 for x in tune})
        self.assertEqual(len({x[12] for x in tune}), 64)

    def test_only_documented_fields_change(self):
        mutable = (0x007FFF02, 2, 8, 1 << 25, 4095, 0x3FFC, 0x7C00)
        for seed in (0, 1, 2, 3, 0xDEADBEEF, 0xFFFFFFFF):
            rows = list(reg.expected_frames(seed, self.board))
            start = rows[-1][8:]
            for row in rows:
                self.assertTrue(
                    all(
                        not (before ^ after) & ~mask
                        for mask, before, after in zip(mutable, start, row[8:], strict=True)
                    )
                )
            self.assertEqual(rows[-2][9:], rows[-1][9:])

    def test_coverage_and_traces(self):
        groups = Counter()
        verdicts = Counter()
        for group, vector, expected in reg.cases(self.rows):
            groups[group] += 1
            if vector[0] in (1, 14):
                self.assertEqual(expected, reg.failure(reg.DEVICE, vector[1]))
            verdicts[
                "passed" if not expected[0] else ("rejected_after_return" if expected[1] else "stopped")
            ] += 1
        self.assertEqual(groups["readback_bit"], 529 * 7 * 32)
        self.assertEqual(groups["omitted_byte"], 529 * 7 * 4)
        self.assertEqual(verdicts, {"passed": 44, "rejected_after_return": 4096, "stopped": 154017})
        records = json.loads(reg.STOCK.with_name("qemu-msdc-timing.json").read_bytes())
        self.assertEqual([row["build"] for row in records], ["DEBUG_GCC", "RELEASE_GCC"])
        traces = [
            sha256(
                b"".join(reg.FRAME.pack(*f) for f in reg.expected_frames(seed, self.board))
            ).hexdigest()
            for seed in (0, 1, 2, 3, 0xDEADBEEF, 0xFFFFFFFF)
        ]
        for report in records:
            self.assertIs(report["hardware_test"], False)
            self.assertIsNone(report["measured_hz"])
            self.assertEqual(
                report["checks"], dict(cases=sum(groups.values()), groups=groups, verdicts=verdicts)
            )
            self.assertEqual(report["fields_sha256"], sha256(reg.STOCK.read_text().encode()).hexdigest())
            self.assertEqual(report["trace_sha256"], traces)
            self.assertEqual(report["simulated_cfg"], [f"0x{x[8]:08x}" for x in self.rows if not x[3]])
            self.assertEqual(report["frame_steps"], Counter(str(x[0]) for x in self.rows))
            self.assertEqual(report["frame_count"], len(self.rows))
            self.assertEqual(report["nominal_hz"], dict(entry=47999985, high=191999939))
            self.assertEqual(set(report["object_sha256"]), set(reg.OBJECTS))
            shell = report["qemu_system"]
            self.assertEqual(
                [
                    shell[k]
                    for k in (
                        "disks",
                        "timing_calls_per_boot",
                        "cases_per_call",
                        "invalid_argv_per_boot",
                    )
                ],
                [0, 2, 6, 1],
            )
            self.assertEqual(
                [(r["tree"], r["shape"], r["el"]) for r in shell["boots"]],
                list(
                    itertools.product(("synthetic", "stock"), ("mblocks", "ranks", "contiguous"), (1, 2))
                ),
            )


if __name__ == "__main__":
    unittest.main()
