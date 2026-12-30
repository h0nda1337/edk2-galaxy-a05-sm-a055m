"""Regression checks for the diskless 50-entry clock/GPT comparison."""

import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import check_pit_layout as pit
import gpt_fixture as gpt


def dummy_rows():
    # No byte from a Samsung PIT or a device is needed for the unit tests.
    rows = [(n, pit.FIRST+n-1, 1, f"p{n}") for n in range(1, 49)]
    rows.append((49, pit.FIRST+48, pit.USERDATA-pit.FIRST-48, "last"))
    rows.append((50, pit.USERDATA, 0, "userdata"))
    return rows


class PitReplayTest(unittest.TestCase):
    def test_only_pinned_factory_files(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.pit"
            for length in (0, 7800, 16384):
                path.write_bytes(bytes(length))
                with self.assertRaises(ValueError):
                    pit.factory_rows(path)

    def test_disallow_gaps_overlaps_and_variable_nonfinal_slots(self):
        for index, value in ((0, (1, 34, pit.FIRST-34, "gap")), (1, (2, pit.FIRST, 1, "overlap")),
                             (0, (9, pit.FIRST, 1, "index")), (4, (5, pit.FIRST+4, 0, "early")),
                             (49, (50, pit.USERDATA, 1, "userdata")), (49, (50, pit.USERDATA, 0, "other"))):
            items = dummy_rows()
            items[index] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                pit.dense_table(items)
        for end in (pit.USERDATA-1, pit.LAST+1):
            with self.assertRaises(ValueError):
                pit.dense_table(dummy_rows(), end)
        with self.assertRaises(ValueError):
            pit.dense_table(dummy_rows()[:-1])

    def test_header_array_and_synthetic_tail(self):
        for case in (*pit.CONTROL, *gpt.VARIANT, *pit.ALT):
            with self.subTest(case=case):
                table = pit.simulate(dummy_rows(), case)
                self.assertEqual(len(table), 36*512)
                header = gpt.HEADER.unpack_from(table, 512)
                size, crc = header[2:4]
                offset, count, width, checksum = header[-4:]
                raw = table[512:512+size]
                struct.pack_into("<I", raw, 16, 0)
                self.assertEqual(zlib.crc32(raw), crc)
                self.assertEqual(header[6], pit.ALT.get(case, pit.SECTORS - 1))
                self.assertEqual(header[7], pit.FIRST if case == "first-8192" else 34)
                array = table[offset*512:offset*512+count*width]
                self.assertEqual(zlib.crc32(array), checksum)
                self.assertFalse(any(array[50*width:]))
                identifiers = set()
                for i in range(50):
                    typ, uid, start, end, _, _ = pit.SLOT.unpack_from(array, i*width)
                    self.assertTrue(any(typ) and any(uid))
                    self.assertNotIn(uid, identifiers)
                    identifiers.add(uid)
                    self.assertEqual(start, dummy_rows()[i][1])
                    self.assertFalse(any(array[i*width+128:(i+1)*width]))
                self.assertEqual(end, header[8])
                self.assertEqual(end, pit.LAST - (2048 if case == "shorter-data" else 0))
                self.assertEqual(table[34*512:], pit.lab.make_table("ok")[34*512:])

    def test_archived_comparison(self):
        data = json.loads((pit.RESULTS / "qemu-pit-layout.json").read_bytes())
        self.assertIs(data["hardware_test"], False)
        self.assertIs(data["synthetic"], True)
        self.assertEqual(data["factory_pit_sha256"], pit.FACTORY_SHA256)
        self.assertEqual((data["numbered_entries"], data["observed_cfg"]), (50, "02200199"))
        self.assertEqual(data["levels"], [1, 2])
        self.assertEqual(data["assumed_last_lba"], [pit.LAST, pit.LAST-2048])
        self.assertEqual(len(pit.CASES), len(set(pit.CASES)))
        for profile in (*pit.PROFILES, "emmc-observe"):
            report = data["profiles"][profile]
            code = json.loads((pit.RESULTS / f"{profile}-code.json").read_bytes())
            self.assertTrue(report["matches_archived_fd"])
            self.assertEqual(report["firmware_sha256"], code["fd_sha256"])
            self.assertEqual(report["runs_verified"], 4*len(pit.CASES))
            self.assertEqual(list(report["layouts"]), list(pit.CASES))
            passed, stopped, _ = pit.lab.matrix(profile)
            successes = 0
            for case, result in report["layouts"].items():
                expected = pit.expected(profile, case)
                if expected in passed:
                    successes += 4
                    expected_dma = {"emmc-clock": 417, "emmc-gpt": 1251, "emmc-observe": 1668}
                    self.assertEqual(result, dict(read=True, dma_starts=expected_dma[profile]))
                else:
                    self.assertEqual(result["stop"], stopped[expected])
                    if profile != "emmc-clock" and expected != "bad-gpt":
                        self.assertEqual(result["flags"], f"{gpt.FLAGS.get(expected, 0):04X}")
                        self.assertEqual(result["index"], gpt.INDEX.get(expected, 0))
            self.assertEqual(report["outcomes"], dict(read=successes, stop=4*len(pit.CASES)-successes))
        old, new = [data["profiles"][p]["layouts"] for p in pit.PROFILES]
        same = {k for k in pit.CASES if old[k].get("matches_observed_panel")}
        self.assertEqual(len(same), 31)
        self.assertEqual({k for k in same if new[k].get("read")}, set(gpt.VARIANT))
        self.assertEqual([k for k in pit.CASES if old[k].get("read") and not new[k].get("read")],
                         ["boot-overlap"])
        self.assertEqual(new["boot-overlap"]["index"], 36)
        self.assertTrue(all(new[k]["flags"] == "0010" for k in pit.ALT))


if __name__ == "__main__":
    unittest.main()
