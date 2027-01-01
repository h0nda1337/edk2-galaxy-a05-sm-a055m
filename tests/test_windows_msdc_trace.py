"""Offline tests of virtual Windows counter and launch evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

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
