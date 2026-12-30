"""Validate the AArch64 state retained after the Shell loader exits boot services."""

import struct
import zlib

from check_phone_framebuffer import BASE
from expanded_memory import combine
from memory_report import PAGE, REPORT_BYTES, check_map, read_inventory, report_register
from qemu_signals import (APPLICATION, EXIT_EVENT, EXITED, HANDOFF_ERROR, HANDOFF_OK, LOADER,
                          RAM_READY, RAM_WRITTEN, STALE_KEY)

HEADER = struct.Struct("<8s15Q")
DESCRIPTOR = struct.Struct("<I4x4Q")
MAX_MAP = 64 * 1024
RUNTIME = 1 << 63


def table_crc(data, magic):
    signature, revision, size, crc, reserved = struct.unpack_from("<8sIIII", data)
    if (signature != magic or revision != 0x20046 or size != len(data) or reserved or
            zlib.crc32(data[:16] + bytes(4) + data[20:]) != crc):
        raise ValueError(f"Invalid UEFI table or CRC after exit: {magic}")


def descriptors(data, width, regions):
    if not DESCRIPTOR.size <= width <= 256 or width % 8 or len(data) % width:
        raise ValueError("Invalid UEFI descriptor size")
    records = []
    for offset in range(0, len(data), width):
        kind, addr, virtual, pages, attrs = DESCRIPTOR.unpack_from(data, offset)
        if (kind > 7 or addr % PAGE or virtual or not pages or
                bool(attrs & RUNTIME) != (kind in (5, 6))):
            raise ValueError(f"Unexpected UEFI descriptor at {addr:#x} type {kind} attributes {attrs:#x}")
        records.append((addr, addr + pages * PAGE, kind))
    if combine((a, b, k == 0) for a, b, k in records) != regions:
        raise ValueError("Post-exit memory map differs from the supplied banks and reservations")
    return records


def inspect_exit(command, endpoint, fixture, regions, pcs, pitch, retry, status_expected=0):
    dump = endpoint.with_suffix(".handoff")

    def read(address, size):
        if not any(a <= address <= b - size and not blocked for a, b, blocked in regions):
            raise ValueError(f"Report references unmapped memory at {address:#x}")
        command("pmemsave", {"val": address, "size": size, "filename": str(dump)})
        data = dump.read_bytes()
        if len(data) != size:
            raise ValueError("Short handoff read")
        return data

    base = report_register(command)
    (signature, system, image, image_size, fb, row, length, key, width, version, attempts,
     events, extra, original_key, year, status) = HEADER.unpack(read(base, HEADER.size))
    if (signature != b"A05EBS01" or base % PAGE or fb != BASE or row != pitch or
            not 0 < length <= MAX_MAP or version != 1 or not image_size or status != status_expected or
            events != 1 or attempts != 1 + retry or not 1900 <= year <= 9999):
        raise ValueError("Invalid post-exit state or runtime clock")
    if bool(extra) != retry or (original_key != key) != retry or extra % PAGE:
        raise ValueError("Unexpected map-key change or retry allocation")
    records = descriptors(read(base + PAGE, length), width, regions)

    def contains(address, length, kinds):
        if not any(k in kinds and a <= address <= b - length for a, b, k in records):
            raise ValueError(f"Unexpected post-exit memory type at {address:#x}, expected {kinds}")

    contains(base, PAGE + MAX_MAP, (2,))
    contains(image, image_size, (1,))
    if retry:
        contains(extra, PAGE, (2,))
        if base <= extra < base + PAGE + MAX_MAP:
            raise ValueError("Retry allocation overlaps the map")
    # A05SelfTest has returned by the time the new application is loaded.
    # Its former pages can legitimately be reused as boot-services data.
    loader = (LOADER, STALE_KEY, EXIT_EVENT, EXITED, HANDOFF_OK, RAM_READY, RAM_WRITTEN, HANDOFF_ERROR)
    original = [pc for stage, pc in pcs.items() if stage not in loader]
    check_map(read(base + HEADER.size, REPORT_BYTES), read_inventory(fixture), 0x6e000000, regions, original)
    for stage, pc in pcs.items():
        if stage in loader:
            if not image <= pc < image + image_size:
                raise ValueError("Control did not pass to the loaded application")
        elif stage != APPLICATION:
            contains(pc, 4, (3,))

    contains(system, 120, (6,))
    table = read(system, 120)
    table_crc(table, b"IBI SYST")
    vendor, revision = struct.unpack_from("<QI", table, 24)
    console = struct.unpack_from("<6Q", table, 40)
    runtime, boot = struct.unpack_from("<QQ", table, 88)
    if any(console) or boot or revision != 1:
        raise ValueError("Unexpected active console or boot services after exit")
    name = "A05 EDK II\0".encode("utf-16le")
    contains(vendor, len(name), (6,))
    if read(vendor, len(name)) != name:
        raise ValueError("Invalid firmware vendor at runtime")
    contains(runtime, 136, (6,))
    table = read(runtime, 136)
    table_crc(table, b"RUNTSERV")
    clock, = struct.unpack_from("<Q", table, 24)
    contains(clock, 4, (5,))
    return base, records, attempts, events


def verify_exit(command, endpoint, fixture, regions, pcs, pitch, retry):
    _, records, attempts, events = inspect_exit(command, endpoint, fixture, regions, pcs, pitch, retry)
    dump = endpoint.with_suffix(".handoff")
    # The bar lies in the upper margin above the console. It is drawn by
    # the loader without GOP after the success return, using the saved pitch.
    command("pmemsave", {"val": BASE + pitch * 95, "size": pitch * 18, "filename": str(dump)})
    pixel = struct.pack("<I", 0x0063b8ff if retry else 0x0036d79f)
    line = bytes(48 * 4) + pixel * 624 + bytes((720 - 672) * 4)
    data = dump.read_bytes()
    for i in range(18):
        if data[i * pitch:i * pitch + 2880] != (line if 0 < i < 17 else bytes(2880)):
            raise ValueError("Incorrect or missing post-exit stripe")
    free = sum(b - a for a, b, k in records if k == 7)
    reclaimable = sum(b - a for a, b, k in records if k in (3, 4))
    return (f"attempts {attempts}, exit events {events}, {len(records)} descriptors, "
            f"{free / 2**20:.3f} MiB conventional, {reclaimable / 2**20:.3f} MiB boot services, "
            "runtime clock and both table CRCs verified.")
