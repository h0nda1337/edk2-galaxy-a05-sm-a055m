"""Extract the three pinned A055MUBUGDZB2 v4 payloads for a private QEMU run."""

import gzip
import hashlib
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inspect_fd import require
from package_boot_v4 import PAGE, STOCK_SIZE, STOCK_SHA256, check_header
from split_vendor_dtbs import split_dtb_section

VERSION = "6.6.89-android15-8-abA055MUBUGDZB2-4k"
IMAGE_HASH = "5854ba3bb4e66850fc57c2845d050382e4549d5ead7c990069abbc467214054c"
INITRD_HASH = "b9f7bdc1006d3c842aa4d6760781b6256e68128e42a6583a7db56af006b8a329"
FILES = {
    "boot.img": (STOCK_SIZE, STOCK_SHA256),
    "init_boot.img": (8 << 20, "cc674e50538faa367967654cb65a4b6fad6fec338901e39d89dcb109d55b0c7a"),
    "vendor_boot.img": (64 << 20, "4fd0592e758445c5eef824e37f5bd20c3467ad00cade56078a833fc420c2a805"),
}


def original(directory, name):
    size, digest = FILES[name]
    with (directory / name).open("rb") as src:
        data = src.read(size + 1)
    require(len(data) == size and hashlib.sha256(data).hexdigest() == digest,
            f"Expected the A055MUBUGDZB2 TCE original {name}")
    return data


def kernel(stock):
    boot = original(stock, "boot.img")
    size = check_header(boot)
    image = gzip.decompress(boot[PAGE:PAGE + size])
    require(len(image) == 33380864 and hashlib.sha256(image).hexdigest() == IMAGE_HASH,
            "Unexpected A05 Linux Image")
    pe, = struct.unpack_from("<I", image, 60)
    require(image[:2] == b"MZ" and image[56:60] == b"ARM\x64" and
            image[pe:pe + 6] == b"PE\0\0\x64\xaa" and
            struct.unpack_from("<H", image, pe + 24)[0] == 0x20B and
            struct.unpack_from("<H", image, pe + 24 + 68)[0] == 10,
            "Expected an ARM64 Image with a PE32+ EFI application stub")
    return image


def ramdisk(stock, base):
    # Preserve each LZ4 payload verbatim and concatenate without page padding.
    vendor = original(stock, "vendor_boot.img")
    version, page, _, _, first = struct.unpack_from("<5I", vendor, 8)
    header, dtb, _, table, entries, width, config = struct.unpack_from("<2IQ4I", vendor, 2096)
    require(vendor[:8] == b"VNDRBOOT" and (version, page, header, first) == (4, PAGE, 2128, 9350471)
            and (dtb, table, entries, width, config) == (179898, 108, 1, 108, 0),
            "Unexpected vendor_boot layout")
    start = PAGE + first + (-first % PAGE)
    offset = start + dtb + (-dtb % PAGE)
    require(struct.unpack_from("<2I", vendor, offset) == (first, 0),
            "Expected one complete vendor ramdisk")
    section = vendor[start:start + dtb]
    require(struct.unpack_from(">10I", section) ==
            (0xD7B7AB1E, dtb, 32, 32, 1, 32, 2048, 0, dtb - 64, 64),
            "Expected the original single-entry DT table")
    ((_, tree),) = split_dtb_section(section[64:])
    base.write_bytes(tree)
    init = original(stock, "init_boot.img")
    size, second, _, header = struct.unpack_from("<4I", init, 8)
    require(init[:8] == b"ANDROID!" and (size, second, header) == (0, 3086286, 1584)
            and struct.unpack_from("<I", init, 40)[0] == 4, "Unexpected init_boot layout")
    data = vendor[PAGE:PAGE + first] + init[PAGE:PAGE + second]
    require(len(data) == 12436757 and hashlib.sha256(data).hexdigest() == INITRD_HASH,
            "Unexpected combined A05 initrd")
    return data


def prepare_stock(directory, stock):
    image, initrd = directory / "Image", directory / "initrd.lz4"
    tree = directory / "vendor.dtb"
    image.write_bytes(kernel(stock))
    initrd.write_bytes(ramdisk(stock, tree))
    return (image, initrd), tree
