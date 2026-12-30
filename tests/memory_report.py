"""Check SEC's RAM inventory and the EFI application's GetMemoryMap result."""

import re
import struct
import subprocess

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


def check_map(data, inventory, pool_end):
    if len(data) != REPORT_BYTES:
        raise ValueError("Short RAM report")
    magic, banks, declared, base, size, count, free, largest, allocated = HEADER.unpack_from(data)
    if magic != b"A05MEM01" or (banks, declared) != inventory:
        raise ValueError("SEC RAM inventory does not match the supplied tree")
    if size != POOL or base + size != pool_end or not 0 < count <= MAX_ITEMS:
        raise ValueError("Unexpected UEFI pool or descriptor count")
    records = sorted(RECORD.iter_unpack(data[HEADER.size:HEADER.size + count * RECORD.size]))
    cursor = base
    unused = []
    found = False
    for address, pages, kind in records:
        if address != cursor or not pages or address + pages * PAGE > pool_end:
            raise ValueError("UEFI map has a gap, overlap or out-of-pool allocation")
        cursor += pages * PAGE
        if kind == CONVENTIONAL:
            unused.append(pages)
        if kind == LOADER_DATA and address <= allocated < cursor and not allocated % PAGE:
            found = True
    if cursor != pool_end or not found or not unused or (sum(unused), max(unused)) != (free, largest):
        raise ValueError("EFI memory results disagree with the recorded descriptors")
    return (f"RAM in SEC {banks} banks, {declared} bytes, EFI {size // PAGE} pages, "
            f"{free} conventional ({free / 256:.3f} MiB), largest {largest} pages, "
            f"{count} descriptors at pool {base:#x}")


def verify_memory(command, endpoint, fixture, pool_end):
    registers = command("human-monitor-command", {"command-line": "info registers"})
    result = re.search(r"\bX19=\s*(?:0x)?([0-9a-f]+)", registers, re.I)
    if result is None:
        raise RuntimeError("Cannot locate the BDS memory report")
    address = int(result[1], 16)
    if address % 8 or not pool_end - POOL <= address <= pool_end - REPORT_BYTES:
        raise RuntimeError(f"BDS report outside the selected pool at {address:#x}")
    dump = endpoint.with_suffix(".ram")
    command("pmemsave", {"val": address, "size": REPORT_BYTES, "filename": str(dump)})
    print(check_map(dump.read_bytes(), read_inventory(fixture), pool_end))
