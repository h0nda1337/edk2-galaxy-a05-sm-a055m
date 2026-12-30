"""Check EFI, kernel and userspace measurements without exporting guest logs."""

import re

from expanded_memory import combine
from linux_initramfs import DEBIAN
from linux_stock import VERSION

RAM = re.compile(rb"RAM\s+(\d+) banks\s+(\d+) MiB described\s+(\d+) MiB free at self-test")
MAP = re.compile(rb"A05 map\s+(\d+) free\s+(\d+) reserved\s+(\d+) log pages")
LINUX_RAM = re.compile(rb"Memory: (\d+)K/(\d+)K available")
MODULES = ("bootprof", "sec_debug", "sec_ext", "sec_extra_info")
LAST = b"init: Loaded kernel module /lib/modules/sec_extra_info.ko"
PANIC = b"Kernel panic - not syncing:"
OOPS = b"Internal error: Oops:"
MAX_SERIAL = 512 * 1024


def single(pattern, data):
    matches = list(pattern.finditer(data))
    if len(matches) != 1:
        raise ValueError(f"Expected one memory report for {pattern.pattern!r}")
    return tuple(map(int, matches[0].groups()))


def ordered(data, required):
    offset = 0
    for key in required:
        start = data.find(key, offset)
        if start < 0:
            raise ValueError(f"Missing or out of order: {key!r}")
        offset = start + len(key)
    return offset


def check_output(data, level, inventory, blocked, logs, *, ranges=None, stride=2880, ramboot=False):
    if not data or len(data) > MAX_SERIAL or b"A05 Linux returned" in data:
        raise ValueError("Missing, excessive or unsuccessful EFI serial output")
    data = re.sub(rb"\x1b\[[0-9;?=]*[a-zA-Z]", b"", data)
    banks, declared = inventory
    free, reserved, mapped = single(MAP, data)
    if (single(RAM, data) != (banks, declared >> 20, free >> 8) or
            not 0 < free * 4096 <= declared - blocked or
            mapped * 4096 != logs or (reserved + mapped) * 4096 != blocked):
        raise ValueError("SEC, EFI and LK disagree on the RAM accounting")
    available, total = single(LINUX_RAM, data)
    if not 0 < available <= total - logs // 1024 or total * 1024 != declared - reserved * 4096:
        raise ValueError("Linux did not receive the expected EFI memory")
    kernel = VERSION if ranges is None else DEBIAN
    source = (b"A05 BDS  EFI kernel in RAM, LK initrd at 0x47c80000." if ramboot else
              b"A05 BDS  Loading the AArch64 EFI kernel from QEMU.")
    end = ordered(data, (
        b"A05 map ", source,
        b"EFI stub: Booting Linux Kernel",
        b"EFI stub: Loaded initrd from LINUX_EFI_INITRD_MEDIA_GUID device path",
        b"EFI stub: Using DTB from configuration table", b"EFI stub: Exiting boot services",
        b"Linux version " + kernel.encode(), b"efi: EFI v2.7 by A05 EDK II",
        b"GICv3: CPU0: found redistributor 0 region 0:0x000000000c040000",
        b"Remapping and enabling EFI services.", f"CPU: All CPU(s) started at EL{level}".encode(),
    ))
    counters = {
        "entry_el": level, "banks": banks, "declared_bytes": declared,
        "efi_free_pages": free, "efi_reserved_pages": reserved, "mapped_log_pages": mapped,
        "linux_total_kib": total, "linux_available_kib": available, "kernel": kernel,
        "vmap_warning": b"WARNING:" in data and b"pc : vmap+" in data,
        "efi_rng_unavailable": b"EFI_RNG_PROTOCOL unavailable" in data,
    }
    if ranges is not None:
        return check_control(data, end, counters, ranges, stride)
    end += ordered(data[end:], (
        b"[DEFEX] Rules signature verified successfully", b"Run /init as init process",
        b"init: init first stage started",
        *(f"init: Loaded kernel module /lib/modules/{module}.ko".encode() for module in MODULES),
    ))
    if any(token in data[:end] for token in (PANIC, OOPS, b"Unable to handle kernel")):
        raise ValueError("Kernel failure before the Android milestone")
    tail = data[end:]
    stage = "observation ended after first-stage init"
    if OOPS in tail or PANIC in tail or b"Unable to handle kernel" in tail:
        if not re.search(rb"pc : readl\+0x[0-9a-f]+/0x[0-9a-f]+ \[aee_hangdet\]", tail):
            raise ValueError("Unclassified kernel failure after first-stage init")
        stage = "aee_hangdet kernel panic" if PANIC in tail else "aee_hangdet kernel oops"
    return {**counters, "android_first_stage": True, "confirmed_modules": list(MODULES),
            "later_state": stage}


def check_control(data, start, counters, ranges, stride):
    if any(token in data for token in (PANIC, OOPS, b"Unable to handle kernel", b"test failed")):
        raise ValueError("The Debian control did not boot cleanly")
    ordered(data[start:], (
        b"efifb: framebuffer at 0x75e50000",
        f"efifb: mode is 720x1600x32, linelength={stride}".encode(),
        b"Run /init as init process", b"A05-PID1 started",
        f"A05-PID1 kernel {DEBIAN} machine aarch64".encode(),
        b"A05-PID1 MemTotal:", b"A05-PID1 MemFree:", b"A05-PID1 sysinfo ",
        b"A05-PID1 System RAM ", b"A05-PID1 verified 33554432 words of 64 bits",
        f"A05-PID1 fb0 720x1600x32 stride {stride} base 0x75e50000".encode(),
        b"A05-PID1 EFI handoff verified",
    ))
    total, = single(re.compile(rb"A05-PID1 MemTotal:\s+(\d+) kB"), data)
    free, = single(re.compile(rb"A05-PID1 MemFree:\s+(\d+) kB"), data)
    actual, = single(re.compile(rb"A05-PID1 sysinfo (\d+) bytes"), data)
    if not 0 < free <= total <= counters["linux_total_kib"] or total * 1024 != actual:
        raise ValueError("sysinfo and /proc/meminfo disagree")
    items = re.findall(rb"A05-range ([0-9a-f]+)-([0-9a-f]+) : (System RAM|reserved)", data)
    records = [(int(a, 16), int(b, 16) + 1, name) for a, b, name in items]
    if combine((a, b, False) for a, b, _ in records) != ranges:
        raise ValueError("Linux physical ranges differ from the EFI handoff")
    ram = [(a, b) for a, b, name in records if name == b"System RAM"]
    size = sum(b - a for a, b in ram)
    last = max(b for _, b in ram) - 1
    summary = re.findall(rb"A05-PID1 System RAM (\d+) bytes last 0x([0-9a-f]+)", data)
    if (len(summary) != 1 or int(summary[0][0]) != size or int(summary[0][1], 16) != last or
            last < 1 << 32 or size < actual or
            sum(b - a for a, b, _ in records) != counters["linux_total_kib"] * 1024):
        raise ValueError("Incomplete high memory or inconsistent Linux range summary")
    return {**counters, "userspace_memtotal_kib": total, "userspace_memfree_kib": free,
            "system_ram_bytes": size, "last_ram_address": hex(last),
            "framebuffer_stride": stride, "verified_bytes": 256 << 20,
            "later_state": "PID 1 running, EFI and RAM verified"}
