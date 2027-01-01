"""Check the virtual firmware's tables without proprietary media or a physical DTB."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_windows_board as verify  # noqa: E402
import windows_virtual_acpi as board  # noqa: E402
from package_boot_v4 import NATIVE_PROFILES  # noqa: E402


def descriptor():
    return dict(
        hardware_cpus=[(i << 8, "synthetic") for i in range(8)],
        timers_gsiv_flags=[(29, 2), (30, 2), (27, 2), (26, 2)],
        gicd=0x0C000000,
        gicr=0x0C040000,
        gicr_length=0x200000,
        pmu_gsiv=23,
        maintenance_gsiv=25,
    )


def change(data, pos, mask=1):
    bad = bytearray(data)
    bad[pos] ^= mask
    bad[9] = (bad[9] - sum(bad)) & 255
    return bytes(bad)


def source():
    cpus = "".join(
        f'cpu@{i << 8:x} {{ reg = <{i << 8}>; compatible = "arm,cortex-a{55 if i < 6 else 75}"; }};\n'
        for i in range(8)
    )
    return (
        """/dts-v1/;
/ {
    #address-cells = <2>; #size-cells = <2>;
    cpus { #address-cells = <1>; #size-cells = <0>;
    """
        + cpus
        + """
    };
    psci { method="smc"; compatible="arm,psci-1.0"; };
    interrupt-controller { compatible="arm,gic-v3";
        reg = <0 0xc000000 0 0x40000 0 0xc040000 0 0x200000>;
        interrupts = <1 9 4 0>;
    };
    timer { compatible="arm,armv8-timer"; clock-frequency=<13000000>;
        interrupts = <1 13 8 0 1 14 8 0 1 11 8 0 1 10 8 0>;
    };
    pmu { interrupts=<1 7 8 0>; };
};
"""
    )


class BoardTest(unittest.TestCase):
    def test_report(self):
        recorded = json.loads((ROOT / "docs/results/windows-virtual-board.json").read_bytes())
        self.assertIs(recorded["hardware_test"], False)
        self.assertNotIn("qemu-linux", NATIVE_PROFILES)
        a, b = (recorded[n]["text_sections"] for n in ("readonly", "overlay"))
        self.assertEqual(len(a), 33)
        self.assertEqual(set(a), set(b))
        self.assertEqual({k for k in a if a[k] != b[k]}, {"A05Bds", "RealTimeClock"})
        c = descriptor()
        for raw in (board.madt(c), board.gtdt(c), board.fadt()):
            sig = raw[:4]
            for mode in ("readonly", "overlay"):
                self.assertEqual(verify.parse_table(raw, sig), recorded[mode]["acpi"][sig.decode()])
            with self.assertRaisesRegex(ValueError, "checksum"):
                verify.parse_table(raw[:-1] + bytes([raw[-1] ^ 1]), sig)

    def test_semantic_faults_even_with_valid_checksum(self):
        c = descriptor()
        for raw, fields in [
            (board.madt(c), [48, 52, 64, 68, 72, 76, 80, 88, 124, 136, 617, 712, 720]),
            (board.gtdt(c), [36, 44, 48, 52, 56, 60, 64, 68, 72, 76, 80, 88, 96]),
            (board.fadt(), [45, 112, 129, 131, 132, 140]),
        ]:
            for at in fields:
                with self.subTest(table=raw[:4], offset=at), self.assertRaises(ValueError):
                    verify.parse_table(change(raw, at), raw[:4])

    def test_reject_ambiguous_or_unpinned_input(self):
        for mode in ("readonly", "overlay", "physical"):
            with self.assertRaises(ValueError):
                board.collect(Path(__file__), mode)
        with self.assertRaisesRegex(ValueError, "QEMU lab"):
            verify.images(bytes(3 << 20))

    @unittest.skipUnless(shutil.which("iasl"), "iasl required to build AML")
    def test_aml_models(self):
        c = descriptor()
        tables = board.madt(c) + board.gtdt(c) + board.fadt()
        for mode, hid, other in [
            ("readonly", "LABM0001", "overlay"),
            ("overlay", "LABM0002", "readonly"),
        ]:
            with tempfile.TemporaryDirectory() as td:
                aml, asl = board.dsdt(dict(c, acpi_test_id=hid), Path(td))
            self.assertEqual(asl.count("ACPI0007"), 8)
            self.assertEqual(len(verify.templates(tables + aml, mode)), 4)
            with self.assertRaisesRegex(ValueError, "namespace"):
                verify.templates(tables + aml, other)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                verify.templates(tables + aml + aml, mode)
            for marker in (hid.encode(), b"ACPI0007", struct.pack("<II", 0xBA00000, 4096)):
                with self.assertRaisesRegex(ValueError, "namespace"):
                    verify.templates(tables + change(aml, aml.index(marker)), mode)

    @unittest.skipUnless(shutil.which("dtc") and shutil.which("fdtget"), "device-tree tools required")
    def test_synthetic_device_tree(self):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td) / "unit.dtb"

            def read(text):
                subprocess.run(
                    ["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", tree, "-"],
                    input=text.encode(),
                    check=True,
                )
                with patch.object(board, "PIN", hashlib.sha256(tree.read_bytes()).hexdigest()):
                    return board.collect(tree, "readonly")

            cfg = read(source())
            self.assertEqual(cfg["timers_gsiv_flags"], descriptor()["timers_gsiv_flags"])
            self.assertEqual(cfg["hardware_cpus"][7], (1792, "arm,cortex-a75"))
            self.assertEqual(cfg["emulated_cpus"], ["cortex-a55"] * 8)
            self.assertFalse(cfg["pcie_exposed"])
            for a, b in [
                ("1 7 8", "0 7 8"),
                ("1 13 8", "1 13 4"),
                ("smc", "hvc"),
                ("13000000", "10000000"),
                ("reg = <1792>", "reg = <1793>"),
                ("a75", "a55"),
                ("0xc000000", "0xc010000"),
            ]:
                with self.subTest(token=a), self.assertRaises(ValueError):
                    read(source().replace(a, b))


if __name__ == "__main__":
    unittest.main()
