"""Validate the saved P14 timing study offline without a phone or AArch64 tools."""

from copy import deepcopy
import json
import unittest

from check_read_replay import RESULTS, SOURCES, add_cost, check_output, rows_for, to_ticks
from check_rounds import OBSERVE_HEADER, trace

HZ = 13_000_000
PROFILE = "emmc-observe"


def panel(records):
    lines = trace(PROFILE, HZ, recorded=records)[1]
    return [OBSERVE_HEADER, *(s[2:] for s in lines[-4:-1])]


class SavedReadTimers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((RESULTS / "qemu-read-replay.json").read_bytes())
        cls.samples = {key: rows_for(key, HZ) for key in SOURCES}

    def test_integer_conversion(self):
        for t in range(1, 100):
            ns, residue = divmod(t * 10**9, HZ)
            self.assertEqual(to_ticks(ns, HZ), t)
            self.assertEqual(to_ticks(ns + bool(residue), HZ), t)
        for ns, hz in ((0, HZ), (-1, HZ), (True, HZ), (1000, 0), (1000, 500_000_000),
                       (1000, float(HZ)), (999, HZ), (1001, HZ), (77.0, HZ)):
            with self.subTest(ns=ns, hz=hz), self.assertRaises(ValueError):
                to_ticks(ns, hz)

    def test_only_read_sources(self):
        for name in ("oneui-trace-write", "android-counter", "qemu-read-replay"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                rows_for(name, HZ)
        self.assertIs(self.report["hardware_test"], False)
        self.assertEqual(self.report["device_commands"], 0)
        self.assertEqual(self.report["profile"], PROFILE)
        self.assertEqual(self.report["assumed_counter_hz"], HZ)
        self.assertEqual(self.report["synthetic_panel_header"], OBSERVE_HEADER)
        code = json.loads((RESULTS / "emmc-observe-code.json").read_bytes())
        self.assertEqual(self.report["firmware_sha256"], code["fd_sha256"])
        self.assertEqual(list(self.report["sources"]), list(SOURCES))

    def test_margins_and_last_admissible_tick(self):
        counts = {"calls": 0, "block_span_only": 0}
        tested = 0
        for key, (digest, modes) in self.samples.items():
            saved = self.report["sources"][key]
            self.assertEqual(saved["jsonl_sha256"], digest)
            self.assertEqual(set(saved) - {"jsonl_sha256"}, set(modes))
            for mode, records in modes.items():
                rows = check_output(records, panel(records), HZ)
                counts[mode] += sum(len(calls) for calls, _ in records)
                if mode == "block_span_only":
                    self.assertTrue(all(sum(calls) == wall for calls, wall in records))
                    for row in rows:
                        if row["minimum_margin_ticks"] >= 0:
                            tested += 1
                            row["boundary_meets_target"] = [True, False]
                    for step in (0, 1):
                        costs = [max(0, row["minimum_margin_ticks"] + step) for row in rows]
                        expanded = add_cost(records, costs)
                        at_bound = check_output(expanded, panel(expanded), HZ)
                        for before, after in zip(rows, at_bound, strict=True):
                            slack = before["minimum_margin_ticks"]
                            self.assertEqual(after["minimum_margin_ticks"], min(slack, -step))
                self.assertEqual(rows, saved[mode])
        self.assertEqual(counts, {"calls": 3600, "block_span_only": 2400})
        self.assertEqual(tested, 4)

    def test_bad_input_and_changed_panel(self):
        records = self.samples["oneui-trace-read"][1]["block_span_only"]
        lines = panel(records)
        wrong = [s.replace("F00C65D40", "F00C65D41") for s in lines]
        for bad in (wrong, lines[:-1] + [lines[-1][:-10]]):
            with self.assertRaises(ValueError):
                check_output(records, bad, HZ)
        with self.assertRaisesRegex(ValueError, "nearest-rank"):
            # One tick on every 1 MiB call changes the rank, even if we preserve
            # the row time by using part of the full call's overhead.
            full = self.samples["oneui-trace-read"][1]["calls"]
            shifted = [([t + 1 for t in calls], wall) if i % 3 == 0 else (calls, wall)
                       for i, (calls, wall) in enumerate(full)]
            check_output(shifted, panel(full), HZ)
        with self.assertRaises(ValueError):
            add_cost(records, [0, -1, 0])
        with self.assertRaises(ValueError):
            trace("emmc-system", HZ, recorded=records)
        with self.assertRaises(ValueError):
            trace(PROFILE, HZ, recorded=records[:-1])
        for bad in (0, True, HZ+1, 13.0):
            changed = deepcopy(records)
            changed[0][0][0] = bad
            with self.assertRaises(ValueError):
                trace(PROFILE, HZ, recorded=changed)
        calls, wall = records[0]
        for first in ((calls[:-1], wall), (calls, wall-1), (calls, 4*HZ+1)):
            with self.assertRaises(ValueError):
                trace(PROFILE, HZ, recorded=[first, *records[1:]])
        with self.assertRaises(ValueError):
            trace(PROFILE, HZ, recorded=[(c, 2*HZ) for c, _ in records])


if __name__ == "__main__":
    unittest.main()
