"""Offline checks for P14 transcripts, cross-profile isolation and evidence."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import check_phone_storage as lab
import observe_fixture as obs
from a05_gpt_report import decode, identity
from check_msdc_clock_sources import SOURCE, check_source
from compare_emmc_read import compare
from summarize_observe import PROFILE, RESULTS, checked_rows, expected_inputs

PIO = "A05P14 122142720 H01 T57 R8 L03 C02200199 P0602 G2 V0 PIO"
CFG = "CFG 02200199  MODE 1 CKPDN 0 RST 0 CKSTB 1"
CMD = "CMD17 EVT 00001100 R1 00000900 SET 1 BACK 1"


def result(name):
    return json.loads((RESULTS / (name + ".json")).read_bytes())


class Observe(unittest.TestCase):
    def test_host_link_fields(self):
        check_source(result("msdc-clock-map"), SOURCE.with_name("Observe.c").read_text(encoding="utf-8"))
        first = identity(PIO)
        self.assertEqual((first["timing"], first["method"], first["sectors"]), ("HS", "PIO", 122142720))
        self.assertTrue(first["hs200_1v8_advertised"] and first["hs400_1v8_advertised"])
        self.assertIsNone(first["payload_compared_bytes"])
        link = first["link_observation"]
        self.assertEqual((link["generic_cmd6_ms"], link["msdc_cfg"]), (30, 0x02200199))
        self.assertIsNone(link["signal_uv"])
        self.assertIsNone(link["actual_hz"])
        self.assertEqual([s["input"] for s in link["selectors"]], ["univpll1_d4", "univpll_d5"])
        self.assertEqual([s["infra_gate_bit"] for s in link["selectors"]], [0, 1])
        drive = identity(obs.header("drive", 0x300083, False))
        self.assertFalse(drive["hs400_advertised"])
        self.assertEqual(drive["timing"], "HS")
        self.assertEqual(drive["link_observation"]["drive_strength_code"], 3)
        self.assertEqual(drive["link_observation"]["generic_cmd6_ms"], 2550)
        self.assertEqual(drive["link_observation"]["selectors"][1]["input"], "msdcpll_ck")
        self.assertIsNone(identity(PIO.replace("L03", "L00"))["link_observation"]["generic_cmd6_ms"])
        longest = PIO.replace("122142720", "4294967295")
        self.assertEqual((len(longest), identity(longest)["sectors"]), (58, 0xffffffff))

    def test_malformed_observations(self):
        for before, after in (("H01", "H14"), ("L03", "LZ3"), ("T57", "T7"), ("P0602", "P060A"),
                              ("G2", "G4"), ("R8", "R9"), ("V0", "V1"), ("V0", "V8"),
                              ("PIO", "DMA"), ("122142720", "4294967296"), ("122142720", "21979169"),
                              ("0199", "0198"), ("0199", "019D"), ("0199", "01B9"), ("P14", "P13")):
            with self.subTest(after=after), self.assertRaises(ValueError):
                identity(PIO.replace(before, after))

    def test_stops_do_not_produce_measurements(self):
        for stop in (*obs.HEADER.values(), "GPT SIGNATURE", "CLOCK PATH CHANGED"):
            cmd = CMD.replace("17", "18") if stop == "CLOCK PATH CHANGED" else CMD
            lines = [PIO, "STOP  " + stop, CFG, cmd]
            report = decode(lines)
            self.assertEqual((report["stop"], report["host_restored"]), (stop, True))
            self.assertIsNone(report["read_metrics"])
            with self.assertRaises(ValueError):
                compare(lines)
            for before, after in (("SET 1", "SET 0"), ("CKSTB 1", "CKSTB 0"), ("CMD1", "CMD2"),
                                  ("CFG 02200199", "CFG 02200299")):
                with self.assertRaises(ValueError):
                    decode([s.replace(before, after) for s in lines])
        late = [PIO.replace("PIO", "X3"), "STOP  CLOCK PATH CHANGED", CFG, CMD.replace("17", "18")]
        self.assertIsNone(decode(late)["read_metrics"])
        with self.assertRaises(ValueError):
            compare(late)
        bad = [PIO, "STOP  GPT HEADER F0010 I0 SET 1 BACK 1",
               f"REV 00010000 SIZE 0000005C MY 00000001 ALT {122142718:08X}",
               f"U 00000022 {122142720 - 34:08X} A 00000002 N 00000080 E 00000080"]
        self.assertEqual(decode(bad)["conditions"], ["alternate_lba"])
        with self.assertRaises(ValueError):
            decode([s.replace("SET 1", "SET 0") for s in bad])

    def test_complete_panel(self):
        rows = ["SEQ 1M 65.000 MB/S P50 15000000 P95 16100000 NS",
                "SEQ 128K 56.000 MB/S P50 2300000 P95 2400000 NS",
                "RND 4K 12.000 MB/S P50 300000 P95 350000 NS"]
        header = PIO.replace("V0 PIO", "V4 X3")
        data = compare([header, *rows])
        self.assertEqual((data["variant"], data["profile"], data["method"]), (4, PROFILE, "DMA"))
        self.assertEqual((data["timed_bytes_compared"], data["rounds"]), (99*2**20, 3))
        self.assertTrue(data["factory_crc_checked"] and data["paired_system"])
        self.assertTrue(all("system_control" in r for r in data["rows"]))
        self.assertFalse(data["all_read_targets_met"])
        for bad in (PIO, header.replace("V4", "V8"), header.replace(" X3", " S99 X3")):
            with self.assertRaises(ValueError):
                compare([bad, *rows])

    def test_qemu_deltas(self):
        new, old = result("qemu-storage-observe"), result("qemu-storage-system")
        self.assertEqual(new["cache_trace"], old["cache_trace"])
        self.assertEqual((new["matrix_guest_counter_hz"], new["cache_guest_counter_hz"]),
                         (62500000, 13000000))
        self.assertEqual(new["rollback_tar_sha256"], old["rollback_tar_sha256"])
        self.assertEqual(new["dtb_sha256"], result("a05-hs400-board")["dtb_sha256"])
        self.assertEqual(new["nominal_per_run"]["reads"], old["nominal_per_run"]["reads"] + 2)
        self.assertEqual(new["nominal_per_run"]["bytes"], old["nominal_per_run"]["bytes"] + 1024)
        self.assertEqual(new["nominal_per_run"]["clock_path_mask"], 511)
        self.assertEqual(set(new["observation_faults"]), set(obs.STOP))
        for case, row in new["observation_faults"].items():
            before = case in obs.BEFORE
            if case in obs.HEADER:
                expected = (2 if case == "header-second" else 3, 0, 0, 7)
            else:
                expected = (391, 385, 0, 63) if before else (2059, 2053, 1668, 511)
            self.assertEqual((row["reads"], row["window_requests"], row["dma_starts"],
                              row["clock_path_mask"]), expected)
            self.assertEqual(row["dma_starts"], row["dma_stops"])
            self.assertEqual(row["result"], "stop")

    def test_reports_need_distinct_inputs(self):
        hashes = {"RELEASE": "R", "DEBUG": "D"}
        inputs = expected_inputs(hashes, "T", "DTB")
        self.assertEqual(len(inputs), 6)
        with self.assertRaises(ValueError):
            expected_inputs({"RELEASE": "R", "DEBUG": "R"}, "T", "DTB")
        with TemporaryDirectory() as tmp:
            files = []
            for i, ((fmt, origin, dtb), image) in enumerate(inputs.items()):
                report = dict(hardware_test=False, profile=PROFILE, firmware_sha256=image,
                              factory_snapshot_sha256=lab.SYSTEM_SHA256,
                              origin=dict(format=fmt, input_sha256=origin, dtb_sha256=dtb, fixture_sha256="F"),
                              cases=[dict(case="ok", level=el, result="read", cache_trace={}) for el in (1, 2)])
                path = Path(tmp) / f"{i}.json"
                path.write_text(json.dumps(report), encoding="utf-8")
                files.append(path)
            self.assertEqual(len(list(checked_rows(files, inputs, "F", True))), 12)
            for paths in (files[:-1], files + files[:1], [files[0]]*6):
                with self.assertRaises(ValueError):
                    list(checked_rows(paths, inputs, "F", True))
            with self.assertRaises(ValueError):
                list(checked_rows(files, inputs, "foreign", True))
            with self.assertRaises(ValueError):
                list(checked_rows(files, inputs, "F", False))


if __name__ == "__main__":
    unittest.main()
