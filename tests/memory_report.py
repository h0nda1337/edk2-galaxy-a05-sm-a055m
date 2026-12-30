"""Check SEC's RAM inventory and the EFI application's GetMemoryMap result."""

import re
import struct
import subprocess

from expanded_memory import combine

PAGE = 4096
POOL = 64 << 20
HEADER = struct.Struct("<8s8Q")
RECORD = struct.Struct("<3Q")
MAX_ITEMS = 128
REPORT_BYTES = HEADER.size + MAX_ITEMS * RECORD.size
LOADER_DATA = 2
CONVENTIONAL = 7


def read_inventory(tree):
    raw = subprocess.check_output(["fdtget", "-t", "x", tree, "/memory", "reg"])
    cells = [int(n, 16) for n in raw.split()]
    if not cells or len(cells) % 4:
        raise ValueError("Malformed memory ranges")
    sizes = [(hi << 32) + lo for hi, lo in zip(cells[2::4], cells[3::4]) if hi or lo]
    return len(sizes), sum(sizes)


def check_map(data, inventory, pool_end, regions=None, code=()):
    if len(data) != REPORT_BYTES:
        raise ValueError("Short RAM report")
    magic, banks, declared, base, size, count, free, largest, allocated = HEADER.unpack_from(data)
    if magic != b"A05MEM01" or (banks, declared) != inventory:
        raise ValueError("SEC RAM inventory does not match the supplied tree")
    if size != POOL or base + size != pool_end or not 0 < count <= MAX_ITEMS:
        raise ValueError("Unexpected UEFI pool or descriptor count")
    records = sorted(RECORD.iter_unpack(data[HEADER.size:HEADER.size + count * RECORD.size]))
    expanded = regions is not None
    if not expanded:
        regions = [(base, pool_end, False)]
    actual = combine((start, start + pages * PAGE, kind == 0) for start, pages, kind in records)
    if actual != regions:
        raise ValueError("EFI memory map differs from the independently calculated ranges")
    if expanded and sum(end - start for start, end, _ in actual) != declared:
        raise ValueError("The expanded map omits memory from the DTB")
    for pc in code:
        if not any(kind in (1, 3) and addr <= pc < addr + pages * PAGE
                   for addr, pages, kind in records):
            raise ValueError(f"Progress marker outside EFI code at {pc:#x}")
    unused = []
    found = False
    for address, pages, kind in records:
        if address % PAGE or kind > 7:
            raise ValueError("Unaligned or unexpected descriptor in the A05 EFI test")
        if kind == CONVENTIONAL:
            unused.append(pages)
        if kind == LOADER_DATA and address <= allocated < address + pages * PAGE and not allocated % PAGE:
            found = True
    if not found or not unused or (sum(unused), max(unused)) != (free, largest):
        raise ValueError("EFI memory results disagree with the recorded descriptors")
    if expanded and any(hi > 1 << 32 and not blocked for _, hi, blocked in regions):
        if allocated < 1 << 32:
            raise ValueError("Expected a test allocation above 4 GiB")
    pages = sum(n for _, n, _ in records)
    return (f"RAM in SEC {banks} banks, {declared} bytes, EFI {pages} pages, "
            f"{free} conventional ({free / 256:.3f} MiB), largest {largest} pages, "
            f"{count} descriptors, SEC pool {base:#x}, test page {allocated:#x}")


def report_register(command):
    registers = command("human-monitor-command", {"command-line": "info registers"})
    result = re.search(r"\bX19=\s*(?:0x)?([0-9a-f]+)", registers, re.I)
    if result is None:
        raise RuntimeError("Cannot locate the firmware report in X19")
    return int(result[1], 16)


def verify_memory(command, endpoint, fixture, pool_end, regions=None, code=()):
    address = report_register(command)
    usable = regions or [(pool_end - POOL, pool_end, False)]
    if address % 8 or not any(lo <= address <= hi - REPORT_BYTES and not blocked
                              for lo, hi, blocked in usable):
        raise RuntimeError(f"BDS report outside mapped RAM at {address:#x}")
    dump = endpoint.with_suffix(".ram")
    command("pmemsave", {"val": address, "size": REPORT_BYTES, "filename": str(dump)})
    print(check_map(dump.read_bytes(), read_inventory(fixture), pool_end, regions, code))
