"""Small artificial logs for offline tests of the Linux evidence parser."""

import unittest

from linux_initramfs import DEBIAN
from linux_output import MODULES, VERSION, check_output

BANKS = (20, 3807629312)
BLOCKED = 6495 * 4096
LOGS = 10 << 20
LOW = 0x40000000
HIGH = LOW + BANKS[1] - 3935 * 4096


def check(log, control=False):
    return check_output(log, 2, BANKS, BLOCKED, LOGS,
                        ranges=[(LOW, HIGH, False)] if control else None)


def fixture(control=False):
    kernel = DEBIAN if control else VERSION
    lines = [
        "RAM  20 banks  3631 MiB described  3551 MiB free at self-test",
        "A05 map  909234 free  3935 reserved  2560 log pages",
        "A05 BDS  Loading the AArch64 EFI kernel from QEMU.",
        "EFI stub: Booting Linux Kernel",
        "EFI stub: Loaded initrd from LINUX_EFI_INITRD_MEDIA_GUID device path",
        "EFI stub: Using DTB from configuration table",
        "EFI stub: Exiting boot services", f"Linux version {kernel}",
        "efi: EFI v2.7 by A05 EDK II", "Memory: 3465128K/3702648K available",
        "GICv3: CPU0: found redistributor 0 region 0:0x000000000c040000",
        "Remapping and enabling EFI services.", "CPU: All CPU(s) started at EL2",
    ]
    if control:
        lines += [
            "efifb: framebuffer at 0x75e50000", "efifb: mode is 720x1600x32, linelength=2880",
            "Run /init as init process", "A05-PID1 started",
            f"A05-PID1 kernel {kernel} machine aarch64",
            "A05-PID1 MemTotal: 3511120 kB", "A05-PID1 MemFree: 3479716 kB",
            "A05-PID1 sysinfo 3595386880 bytes", f"A05-range {LOW:x}-{HIGH-1:x} : System RAM",
            f"A05-PID1 System RAM {HIGH-LOW} bytes last 0x{HIGH-1:x}",
            "A05-PID1 verified 33554432 words of 64 bits",
            "A05-PID1 fb0 720x1600x32 stride 2880 base 0x75e50000", "A05-PID1 EFI handoff verified",
        ]
    else:
        lines += [
            "[DEFEX] Rules signature verified successfully", "Run /init as init process",
            "init: init first stage started",
            *(f"init: Loaded kernel module /lib/modules/{m}.ko" for m in MODULES),
            "Internal error: Oops: ", "pc : readl+0x1c/0x9c [aee_hangdet]",
            "Kernel panic - not syncing: Oops: Fatal exception",
        ]
    return "\r\n".join(lines).encode()


class LinuxOutputTest(unittest.TestCase):
    def test_android_is_not_a_complete_boot(self):
        result = check(fixture())
        self.assertTrue(result["android_first_stage"])
        self.assertEqual(result["later_state"], "aee_hangdet kernel panic")
        self.assertEqual(result["linux_total_kib"], 3702648)
        self.assertNotIn("userspace_memtotal_kib", result)

    def test_reject_incomplete_or_wrong_android(self):
        for old, new in (
            (b"3702648", b"3692408"), (b"2560 log", b"2559 log"), (b"EL2", b"EL1"),
            (b"Rules signature verified", b""), (b"sec_extra_info", b"sec_debug"),
            (b"Run /init", b"Internal error: Oops: Run /init"), (b"aee_hangdet", b"other"),
            (b"efi: EFI v2.7", b"efi: EFI v2.6"), (b"20 banks", b"21 banks"),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                check(fixture().replace(old, new))
        with self.assertRaises(ValueError):
            check(fixture() * 2)

    def test_control(self):
        result = check(fixture(True), True)
        self.assertEqual(result["verified_bytes"], 256 << 20)
        self.assertEqual(result["system_ram_bytes"], HIGH - LOW)
        self.assertNotIn("android_first_stage", result)

    def test_reject_wrong_pid1_data(self):
        for old, new in (
            (b"33554432", b"33554431"), (b"3595386880", b"3595386881"),
            (b"3479716", b"3911111"), (b"40000000-", b"40001000-"),
            (b"720x1600", b"721x1600"), (b"verified", b"test failed"),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                check(fixture(True).replace(old, new), True)


if __name__ == "__main__":
    unittest.main()
