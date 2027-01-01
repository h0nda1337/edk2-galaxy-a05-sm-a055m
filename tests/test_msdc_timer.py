"""Check the independent mailbox parser and negative QEMU observations."""

import json
from pathlib import Path
import unittest

from decode_msdc_timer import decode, extract
from run_msdc_timer import SCENARIOS, counters, expected

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/results/qemu-msdc-timer.json"
HEADER = (0xD1CE0000, 0xD2000020, 0xD30F4240)


def event(code, values):
    return f"COW event={code:08x} cmd=%d rd=%d writes=%d wr=%d flush=%d ntfs=%d errors=%d" % values


def trace(words=HEADER, terminal=(0x042A8405, 0x04288405), opening=False):
    zero = (0,) * 7
    values = (7, 34304, 1, 4096, 0, 0, 0)
    rows = [
        event(0x45425331, (3, 1536, 0, 0, 0, 2, 0)),
        event(0x01000000, zero),
        event(0x02000000, zero),
    ]
    if not opening:
        rows.append(event(0x03000000, (6, 34304, 0, 0, 0, 0, 0)))
    else:
        values = zero
    return "\n".join(rows + [event(t, values) for t in (*words, *terminal)])


class TimerTest(unittest.TestCase):
    def test_matrix(self):
        report = json.loads(EVIDENCE.read_bytes())
        self.assertEqual(report["profile"], "LABM0002")
        self.assertIs(report["hardware_test"], False)
        self.assertIs(report["windows_guest"], False)
        cases = report["cases"]
        self.assertEqual(len(cases), 24)
        self.assertEqual((report["runs"], report["timer_stops"]), (24, 22))
        for tx in (False, True):
            for i, key in enumerate(SCENARIOS, 1):
                with self.subTest(write=tx, scenario=key):
                    row = cases[("write_" if tx else "read_") + key]
                    if i == 10:
                        self.assertEqual(row, {"success": counters(tx, i)})
                        continue
                    self.assertEqual(row["timer"], decode([int(t, 16) for t in row["words"]]))
                    self.assertEqual(row["timer"], expected(tx, i))
                    self.assertEqual(row["at_stop"], counters(tx, i))

    def test_write_timeout(self):
        result = extract(trace())
        self.assertEqual(
            result["timer"],
            dict(
                direction="write",
                cause="deadline",
                remaining=0,
                poll=32,
                observed_events=0x1108,
                absolute_delta_us=1000000,
                saturated=False,
            ),
        )
        self.assertEqual(result["at_stop"]["write_bytes"], 4096)
        # The identical adapter status can mean different timer failures.
        for kind, first, delta in (
            ("sample_query", 0xD1AE0000, 0xD3000000),
            ("before_start", 0xD1BE0000, 0xD3000000),
        ):
            row = extract(trace((first, HEADER[1], delta)))
            self.assertEqual(row["timer"]["cause"], kind)
            self.assertEqual(row["at_stop"], result["at_stop"])

    def test_open(self):
        words = (0xD1100200, 0xD2000000, 0xD3000000)
        row = extract(trace(words, (0x03000005,), True))
        self.assertEqual(row["timer"]["cause"], "start_query")
        self.assertIsNone(row["timer"]["observed_events"])
        with self.assertRaises(ValueError):
            extract(trace(words, (0x03000005,)))

    def test_malformed(self):
        a, b, c = HEADER
        for words in (
            (),
            (a, b),
            (a, c, b),
            (a, b, c, c),
            (a, b, True),
            (a, b, -1),
            (a | 0x100000000, b, c),
            (0xD1FE0000, b, c),
            (0xD1400101, b, c),
            (0xD1C60080, b, c),
            (0xD1CE0080, 0xD2000000, c),
            (0xD1CE0000, b, 0xD30F423F),
            (0xD1900200, b, 0xD3000000),
            (0xD1900000, 0xD2000000, 0xD3000000),
            (0xD1D01000, b, 0xD3000000),
            (0xD1D21000, 0xD2020000, 0xD3000000),
            (0xD1AE0000, b, c),
            (a, 0xD2020000, c),
        ):
            with self.subTest(words=words), self.assertRaises(ValueError):
                decode(words)

    def test_not_evidence(self):
        lines = trace().splitlines()
        for text in (
            trace((), (0x042A8405,)),
            trace(terminal=()),
            trace(terminal=(0x04288405,)),
            trace(terminal=(0x042A0105,)),
            trace(terminal=(0x042A8405, 0x04280100)),
            trace(terminal=(0x544D5205,)),
            trace().replace("errors=0", "errors=1"),
            trace().replace("cmd=6", "cmd=12"),
            trace().replace("ntfs=0", "ntfs=x"),
            "\n".join(lines[1:]),
            "\n".join(lines + [lines[-1].replace("cmd=7", "cmd=8")]),
            "\n".join(lines[:5] + [lines[-1]] + lines[5:]),
            trace() + "\n" + trace(),
        ):
            with self.assertRaises(ValueError):
                extract(text)


if __name__ == "__main__":
    unittest.main()
