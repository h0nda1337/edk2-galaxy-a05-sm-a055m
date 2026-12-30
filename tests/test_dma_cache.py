"""Host-side fault injection for the optional QEMU cache trace."""

import json
from pathlib import Path
import unittest

from dma_cache import expected_spans, verify_cache


class CacheTrace(unittest.TestCase):
    arena = 0x6dd77000

    @classmethod
    def setUpClass(cls):
        cls.rows = [b"A05-CACHE %s %x %d dsb\n" % span for span in expected_spans(cls.arena)]
        cls.trace = b"".join(cls.rows)

    def test_image_hashes_and_line_counts(self):
        folder = Path(__file__).resolve().parents[1] / "docs/results"
        report = json.loads((folder / "qemu-dma-cache.json").read_bytes())
        images = json.loads((folder / "qemu-storage-verify.json").read_bytes())
        work = json.loads((folder / "qemu-dma-work.json").read_bytes())
        self.assertIs(report["hardware_test"], False)
        self.assertEqual(report["inputs"]["baseline RELEASE FD"], work["baseline"]["firmware_sha256"])
        for name, phase in zip(images["inputs"], ["RELEASE", "DEBUG", "RELEASE"], strict=True):
            self.assertEqual(report["inputs"][name], images["firmware_sha256"][phase])
        self.assertEqual(report["runs_verified"], len(report["inputs"]) * len(report["trees"]) * 2)
        early = b"A05-CACHE I 6dfeda81 95 split\n"
        result = verify_cache(early + self.trace, self.arena)
        self.assertEqual(result, report["per_run"])
        self.assertEqual(result["payload_ivac_lines"], (4 * 33 * 2**20 + 4 * 4096) // 64)
        self.assertEqual(result["payload_ranges"], 4 * (1 + 2 * 16 + 128 + 256))
        self.assertEqual(result["ranges_ending_in_dsb_sy"], 3 + 7 * 1668)
        self.assertEqual(result["ivac_lines"], result["payload_ivac_lines"] + 9 * 1668 + 128)
        self.assertEqual(result["civac_lines"], (2**20 + 3 * 4096) // 64 + 7 * 1668)

    def test_dma_trace_does_not_tolerate_missing_or_extra_ranges(self):
        # First reference, both halves of the first 1 MiB, final guard.
        for index in (0, 5, 12, 19, -1):
            old = self.rows[index]
            for changed in (b"", old + old, old.replace(b"dsb", b"split"), old.replace(b"dsb", b"bad")):
                with self.subTest(index=index, changed=changed), self.assertRaises(ValueError):
                    verify_cache(self.trace.replace(old, changed, 1), self.arena)
        for index, wrong in [(12, self.rows[19]), (19, self.rows[12]), (5, b"A05-CACHE I 6dd79000 63 dsb\n"),
                             (5, b"A05-CACHE I 6dd79001 64 dsb\n"), (5, b"A05-CACHE C 6dd79000 64 dsb\n")]:
            with self.subTest(index=index, wrong=wrong), self.assertRaises(ValueError):
                verify_cache(self.trace.replace(self.rows[index], wrong, 1), self.arena)

    def test_system_timed_rows_are_prepared_and_invalidated_in_separate_slots(self):
        arena = 0x6b000000
        buffer = arena + 8192
        spans = list(expected_spans(arena, system=True))
        rows = [b"A05-CACHE %s %x %d dsb\n" % span for span in spans]
        trace = b"".join(rows)
        result = verify_cache(trace, arena, system=True)
        self.assertEqual(result["ranges_ending_in_dsb_sy"], 3 + 7 * 1668 + 9)
        self.assertEqual(result["civac_lines"], (115 * 2**20 + 3 * 4096) // 64 + 7 * 1668)
        self.assertEqual(result["payload_ivac_lines"], (132 * 2**20 + 4 * 4096) // 64)
        poison = [i for i, (kind, address, count) in enumerate(spans)
                  if kind == b"C" and address == buffer and count > 1]
        self.assertEqual([spans[i][2] for i in poison], [262144, 262144, 16384] * 3)
        for index in poison:
            with self.assertRaises(ValueError):
                verify_cache(b"".join(rows[:index] + rows[index + 1:]), arena, system=True)
        for first in poison[:3]:
            # Replace the second transfer's IVAC with the first one's.
            index = first + 1 + 7 + 4
            with self.assertRaises(ValueError):
                verify_cache(b"".join(rows[:index] + [rows[index - 7]] + rows[index + 1:]), arena, system=True)
        with self.assertRaises(ValueError):
            verify_cache(trace, arena)

    def test_paired_handoff_does_not_touch_the_next_dma_buffer(self):
        arena = 0x6b000000
        buffer = arena + 8192
        half = 512 * 1024
        for delayed in (False, True):
            spans = list(expected_spans(arena, system=True, overlap=True, delayed=delayed))
            rows = [b"A05-CACHE %s %x %d dsb\n" % span for span in spans]
            trace = b"".join(rows)
            result = verify_cache(trace, arena, True, True, delayed)
            self.assertEqual(result["payload_ivac_lines"], (132 * 2**20 + 4 * 4096) // 64)
            self.assertEqual(result["ranges_ending_in_dsb_sy"], 11688 + 2 * 48)
            # One interior per pair. An immediate completion must place
            # this after both guards. A delayed one drains before HWO.
            interiors = [i for i, (op, a, n) in enumerate(spans) if op == b"I" and n == 8188]
            self.assertEqual(len(interiors), 48)
            for pair, i in enumerate(interiors):
                start = buffer + (pair % 16) * 2 * half
                self.assertEqual(spans[i], (b"I", start + 128, 8188))
                if delayed:
                    self.assertEqual(spans[i-1], (b"C", start + 2 * half - 64, 1))
                    self.assertEqual(spans[i+1], (b"I", arena, 5))
                else:
                    self.assertEqual(spans[i-1], (b"I", buffer + 16 * 2**20, 2))
            for wrong in ((False, False), (True, not delayed)):
                with self.assertRaises(ValueError):
                    verify_cache(trace, arena, True, *wrong)
            for i in (interiors[0], interiors[-1]):
                addr = spans[i][1]
                for replacement in (b"", b"A05-CACHE I %x 8188 dsb\n" % (addr + half),
                                    b"A05-CACHE I %x 8189 dsb\n" % addr,
                                    b"A05-CACHE I %x 8188 split\n" % addr):
                    with self.assertRaises(ValueError):
                        verify_cache(b"".join(rows[:i] + [replacement] + rows[i+1:]),
                                     arena, True, True, delayed)
        with self.assertRaises(ValueError):
            list(expected_spans(self.arena, overlap=True))

    def test_trace_requires_synthetic_controller_and_real_operand_records(self):
        for address in (0, self.arena - 4096, self.arena + 1, 0x6dfff000):
            with self.assertRaises(ValueError):
                verify_cache(self.trace, address)
        for data in (b"", b"A05-CACHE error reading operand\n" + self.trace,
                     b"A05-CACHE I ffffffffffffffc0 2 dsb\n" + self.trace):
            with self.assertRaises(ValueError):
                verify_cache(data, self.arena)
