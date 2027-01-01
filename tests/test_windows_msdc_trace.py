"""Offline tests of virtual Windows counter and launch evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from capture_msdc_idle import sample
from summarize_windows_msdc import (check_launch, collect, snapshot_counters, validate)

BASE = Path(__file__).resolve().parents[1]
REPORT = BASE / "docs/results/qemu-windows-msdc.json"


def launch(cow):
    path = "/lab/os.fd" if cow else "/lab/read.fd"
    os_disk = ["-drive", "id=labcard,if=none,file=/lab/test-cow.qcow2,format=qcow2"] if cow else []
    return ["/lab/qemu", "-machine", "virt,gic-version=3,virtualization=on,acpi=off,its=off",
            "-nic", "none", "-cpu", "cortex-a55,cntfrq=13000000", "-m", "4096", "-display", "none",
            "-serial", "file:/lab/log", "-dtb", "/lab/test.dtb", "-monitor", "none", "-qmp", "unix:/lab/qmp",
            "-device", f"loader,file={path},addr=0x40080000,force-raw=on",
            "-device", "loader,file=/lab/lk-board.dtb,addr=0x4bc80000,force-raw=on",
            "-device", "loader,file=/lab/entry.bin,addr=0x40800000,force-raw=on,cpu-num=0",
            "-device", "loader,addr=0x75e4fffc,data=0x13579bdf,data-len=4",
            "-device", "loader,addr=0x762ce000,data=0x13579bdf,data-len=4",
            "-bios", path, "-no-shutdown", "-no-reboot", "-smp", "8,cores=8,sockets=1,threads=1", *os_disk]


def synthetic(folder):
    (folder / "args.json").write_text(json.dumps(launch(True)))
    (folder / "uart.log").write_text(
        "no PCI, LABM0002\n\\Boot\\BCD 16384\nA05 LAB RAM guard Success\n"
        "A05 LAB two external markers intact\nA05 LAB EXIT BOOT SERVICES\n"
        "PIO HEX TOTAL CMD17 CMD18 BYTES REJECTS NTFS-SECTORS 3 1 1 600 0 2\n")
    events = [
        ("45425331", 3, 1536, 0, 0, 0, 2),
        ("01000000", 0, 0, 0, 0, 0, 0),
        ("02000000", 0, 0, 0, 0, 0, 0),
        ("03000000", 6, 34304, 0, 0, 0, 0),
        ("04280100", 7, 34816, 0, 0, 0, 1),
        ("57000019", 8, 34816, 1, 4096, 0, 1),
        ("464c5331", 8, 34816, 1, 4096, 1, 1),
    ]
    path = folder / "error.log"
    text = "".join(f"COW event={ev} cmd={cmd} rd={rd} writes={w} wr={wr} flush={f} ntfs={n} errors=0\n"
                   for ev, cmd, rd, w, wr, f, n in events)
    path.write_text(text)
    return path, text


class WindowsTrace(unittest.TestCase):
    def test_no_other_disks(self):
        for cow in (False, True):
            a = launch(cow)
            check_launch(a, cow)
            for extra in (["-drive", "if=none"], ["-device", "nvme"], ["-readconfig", "extra"],
                          ["-blockdev", "file"], ["-device", "usb-storage"]):
                with self.assertRaises(ValueError):
                    check_launch(a + extra, cow)
            for i in (a.index("-device")+1, a.index("-cpu")+1, a.index("-bios")+1):
                with self.assertRaises(ValueError):
                    check_launch(a[:i]+["other"]+a[i+1:], cow)
        for s in ("/dev/disk", "/lab/source.qcow2", "/lab/test-cow.qcow2,other=x"):
            with self.assertRaises(ValueError):
                check_launch(launch(True)[:-1]+[f"id=labcard,if=none,file={s},format=qcow2"], True)

    def test_boundary_and_missing_events(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            path, text = synthetic(folder)
            self.assertEqual(collect(folder)["last_logged"]["flushes"], 1)
            for bad in (text.replace("01000000", "02000000"), text.replace("45425331", "00000000"),
                        text.replace("04280100", "04280105"), text.replace("errors=0", "errors=1"),
                        text.replace("wr=4096", "wr=1"), text.replace("flush=1", "flush=0"),
                        text.replace("cmd=7 ", "cmd=3 "), text+"COW event=03\n"):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    collect(folder)

    def test_audit_private_to_public(self):
        coverage = dict(esp_bytes=65536, ntfs_bytes=131072, other_bytes=0)
        gap = dict(offset=50898944*512, bytes=34786*2**20, mib=34786, boundary_clusters=2,
                   guaranteed_zero_between_clusters=34786*2**20-131072)
        equal = dict(primary_mib="a"*64, secondary_mib="b"*64, msr="c"*64)
        legacy = dict(gpt_primary_and_backup=True, ntfs_backup=True, cluster_integrity=True,
                      sentinel_offsets=[gap["offset"], 122142720*512-2**20-4096],
                      virtual_bytes=122142720*512, sentinel_bytes_each=4096, gap=gap,
                      equal_to_base=equal, sourced_from_active_overlay=coverage,
                      prep_sha256="d"*64, cow_sha256="e"*64)
        current = dict(legacy, sourced_from_preparation=coverage, base_sha256="f"*64)
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            synthetic(folder)
            def read(record):
                (folder / "audit.json").write_text(json.dumps(record))
                return collect(folder)["audit"]
            for record in (legacy, current):
                self.assertEqual(read(record), dict(coverage, unchanged_gpt_msr=True,
                                                    ntfs_backup=True, gap_mib=34786))
            for diff in (dict(gap=dict(gap, boundary_clusters=1)), dict(base_sha256="z"*64),
                         dict(ntfs_backup=1), dict(equal_to_base=dict(equal, msr="")),
                         dict(sourced_from_preparation=dict(coverage, other_bytes=65536)),
                         dict(sourced_from_active_overlay=dict(coverage, ntfs_bytes=512)),
                         dict(sourced_from_active_overlay=dict(coverage, other_bytes=False)),
                         dict(sentinel_offsets=[0, 1]), dict(sentinel_bytes_each=1024)):
                with self.subTest(diff=diff), self.assertRaises(ValueError):
                    read(dict(current, **diff))
            with self.assertRaises(ValueError):
                read(dict(legacy, sourced_from_preparation=coverage))

    def test_public_audit_schema(self):
        valid = json.loads(REPORT.read_bytes())["traces"]["clean_restart"]
        for key, value in (("ntfs_bytes", 123), ("esp_bytes", 0), ("other_bytes", False),
                           ("gap_mib", 34786.0), ("path", "private"), ("ntfs_backup", 1)):
            with self.subTest(field=key), self.assertRaises(ValueError):
                validate(dict(valid, audit={**valid["audit"], key: value}))

    def test_stop_must_remain_latched(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            path, text = synthetic(folder)
            fault = "COW event=042a8405 cmd=9 rd=34816 writes=2 wr=8192 flush=1 ntfs=1 errors=0\n"
            path.write_text(text + fault + fault.replace("2a84", "2884"))
            stop = dict(cmd=9, CMD17=4, CMD18=2, read_bytes_mod32=34816, CMD24_25=2,
                        irq=0x1108, fifo=0, block_count=8, errors=0, ntfs_sectors=1, ntfs_requests=1)
            (folder/"timeout.json").write_text(json.dumps(stop))
            with self.assertRaises(ValueError):
                collect(folder)
            self.assertEqual(collect(folder, expect_timeout=True)["timer_stop"]["events"], 2)
            path.write_text(text + fault + fault.replace("wr=8192", "wr=8704"))
            with self.assertRaises(ValueError):
                collect(folder, expect_timeout=True)

    def test_counter_wrap(self):
        last = dict(commands=400000, writes=10000, read_bytes=2**32-512)
        raw = dict(cmd=400002, CMD17=1, CMD18=390000, read_bytes_mod32=512, CMD24_25=10000,
                   irq=0, errors=0, ntfs_sectors=1, ntfs_requests=1)
        self.assertEqual(snapshot_counters(raw, last)["read_bytes"], 2**32+512)
        for change in (dict(read_bytes_mod32=0), dict(cmd=500000), dict(read_bytes_mod32=2**32)):
            with self.assertRaises(ValueError):
                snapshot_counters({**raw, **change}, last)

    def test_dma_pause(self):
        runs = json.loads(REPORT.read_bytes())["traces"]
        report = deepcopy(runs["dma_restart"])
        idle, regs = report.pop("idle"), report.pop("dma_idle")
        report.pop("audit")
        memory = {0xf8: 0x41305744, 0xe0: 83710, 0: 0x0220019b, 0x0c: 0, 0x14: 0,
                  0x90: 0, 0x98: 0, 0x9c: 0, 0xe4: 2835, 0xe8: 66165,
                  0xec: 1717970944, 0xf0: 0, 0xf4: 3354097, 0xfc: 68867}
        seen = []

        def take(change=None, status=("paused",) * 3, drift=None):
            states = iter(status)
            seen.clear()

            def command(op):
                self.assertEqual(op, "query-status")
                return {"status": next(states)}

            def word(address):
                offset = address - 0x0ba00000
                self.assertIn(offset, memory)
                seen.append(offset)
                actual = (change or {}).get(offset, memory[offset])
                return actual + int(offset == drift and seen.count(offset) == 2)

            return sample(command, word, report)

        raw, frame = take()
        self.assertEqual(frame, regs)
        self.assertEqual(snapshot_counters(raw, report["last_logged"]), idle)
        self.assertEqual(sorted(seen), sorted(list(memory) * 2))
        for i in range(3):
            with self.subTest(status=i), self.assertRaises(ValueError):
                take(status=["running" if k == i else "paused" for k in range(3)])
            if i == 0:
                self.assertEqual(seen, [])
        with self.assertRaises(ValueError):
            take(change={0xf8: 0x41305743})
        self.assertEqual(seen, [0xf8])
        for offset in memory:
            with self.subTest(drift=offset), self.assertRaises(ValueError):
                take(drift=offset)
        for offset in (0, 0x0c, 0x14, 0x90, 0x98, 0x9c, 0xf0):
            with self.subTest(bad=offset), self.assertRaises(ValueError):
                take(change={offset: 1})

    def test_dma_pause_pairing(self):
        runs = json.loads(REPORT.read_bytes())["traces"]
        restart = runs["dma_restart"]
        for name in ("winpe_crc", "winpe_read", "timed_restart", "dma_setup"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(dict(runs[name], dma_idle=restart["dma_idle"]))
        for field in ("idle", "read_dma", "dma_idle"):
            bad = deepcopy(restart)
            del bad[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(bad)
        regs = restart["dma_idle"]
        for change in ({"desc": False}, {"commands": regs["commands"] - 1}, {"address": 0}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(dict(restart, dma_idle={**regs, **change}))

    def test_recorded_transfers(self):
        report = json.loads(REPORT.read_bytes())
        self.assertIs(report["hardware_test"], False)
        runs = report["traces"]
        self.assertEqual(runs["winpe_crc"]["open_error"], 4)
        self.assertEqual(runs["winpe_read"]["open_error"], 0)
        self.assertIn("timer_stop", runs["write_timeout"])
        self.assertIn("idle", runs["resume_to_oobe"])
        self.assertIn("audit", runs["resume_to_oobe"])
        setup, restart = runs["clean_setup"], runs["clean_restart"]
        self.assertEqual((setup["bcd_bytes"], restart["bcd_bytes"]), (16384, 24576))
        self.assertEqual(setup["last_logged"]["flushes"], 4)
        self.assertEqual(setup["last_logged"]["commands"], 239790)
        self.assertEqual(restart["idle"]["commands"], 83550)
        self.assertEqual(restart["idle"]["writes"], 14427)
        self.assertEqual(restart["idle"]["read_bytes"], 1725215232)
        self.assertEqual(restart["audit"]["other_bytes"], 0)
        for row in (setup, restart):
            self.assertNotIn("timer_stop", row)
            self.assertEqual(row["open_error"], 0)
            self.assertEqual(row["model"], "LABM0002")
        timed = runs["timed_setup"], runs["timed_restart"]
        self.assertRegex(report["unsigned_arm64_sha256"]["overlay_timer"], r"^[a-f0-9]{64}$")
        self.assertEqual([row["bcd_bytes"] for row in timed], [16384, 24576])
        self.assertEqual(timed[0]["last_logged"]["commands"], 234667)
        self.assertEqual(timed[0]["last_logged"]["flushes"], 4)
        self.assertEqual(timed[1]["idle"]["commands"], 83844)
        self.assertEqual(timed[1]["idle"]["writes"], 14796)
        self.assertEqual(timed[1]["idle"]["read_bytes"], 1722670592)
        for step, ntfs in zip(timed, (878706688, 982253568), strict=True):
            self.assertNotIn("timer_stop", step)
            self.assertNotIn("read_dma", step)
            self.assertEqual(step["open_error"], 0)
            self.assertEqual(step["last_logged"]["errors"], 0)
            self.assertEqual(step["audit"]["ntfs_bytes"], ntfs)
            self.assertEqual(step["audit"]["other_bytes"], 0)
        dma = runs["dma_setup"], runs["dma_restart"]
        self.assertRegex(report["unsigned_arm64_sha256"]["overlay_dma"], r"^[a-f0-9]{64}$")
        self.assertEqual([row["bcd_bytes"] for row in dma], [16384, 24576])
        self.assertEqual(dma[0]["last_logged"]["commands"], 238160)
        self.assertEqual(dma[0]["last_logged"]["flushes"], 4)
        self.assertEqual(dma[1]["idle"]["commands"], 83710)
        self.assertEqual(dma[1]["idle"]["writes"], 14709)
        self.assertEqual(dma[1]["idle"]["read_bytes"], 1717970944)
        for step, starts, dual, size in ((dma[0], 84914, 33197, 2490527744),
                                         (dma[1], 68927, 16902, 1716618240)):
            self.assertNotIn("timer_stop", step)
            self.assertEqual(step["open_error"], 0)
            self.assertEqual(step["last_logged"]["errors"], 0)
            self.assertEqual(step["last_logged"]["read_bytes"], size + 34304)
            self.assertEqual(step["read_dma"], dict(starts=starts, dual=dual, bytes=size, phase=0))
            self.assertEqual(step["audit"]["other_bytes"], 0)
        for name, run in runs.items():
            validate(run)
            self.assertNotIn("folder", run)
            with self.subTest(name=name):
                for part, key in (("uefi", "commands"), ("open", "read_bytes"), ("last_logged", "errors")):
                    bad = deepcopy(run)
                    bad[part][key] += 1
                    with self.assertRaises(ValueError):
                        validate(bad)
        for field, value in (("irq", 1), ("writes", 0), ("ntfs_sectors", 0), ("read_bytes", 1024)):
            bad = deepcopy(runs["resume_to_oobe"])
            bad["idle"][field] = value
            with self.assertRaises(ValueError):
                validate(bad)
        bad = deepcopy(runs["resume_to_oobe"])
        bad["audit"]["other_bytes"] = 512
        with self.assertRaises(ValueError):
            validate(bad)


if __name__ == "__main__":
    unittest.main()
