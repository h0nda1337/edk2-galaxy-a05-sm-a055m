"""Package a gzip-compressed AARCH64 firmware in the A05 stock boot v4 layout."""

import argparse
import gzip
import hashlib
from pathlib import Path
import struct
import zlib

from inspect_fd import FD_SIZE, inspect_fd, require

PAGE = 4096
STOCK_SIZE = 32 << 20
STOCK_SHA256 = "40b8e6d688dcaaf1414ff9777e89cbfb2f19241d79be56970cd4246ad9be84d4"
HEADER_SHA256 = "774543f1e79bad54d2f68201010450b9367e7c5d3dbd4aa410e4c5973c979c94"
BOOT_MAGIC = b"ANDROID!"
HEADER_SIZE = 1584
NATIVE_PROFILES = ("minimal", "board", "emmc-read", "emmc-dma", "emmc-clock", "emmc-gpt", "emmc-verify",
                   "emmc-crc", "emmc-system", "emmc-observe", "emmc-pll", "emmc-reopen", "emmc-tail", "emmc-rescan")


def check_stock(stock):
    require(len(stock) == STOCK_SIZE and hashlib.sha256(stock).hexdigest() == STOCK_SHA256,
            "Expected the exact A055MUBUGDZB2 SM-A055M TCE stock boot.img")


def check_header(image):
    require(PAGE < len(image) <= STOCK_SIZE and image[:8] == BOOT_MAGIC, "Expected Android boot")
    kernel_size, ramdisk, _, length = struct.unpack_from("<4I", image, 8)
    version, = struct.unpack_from("<I", image, 40)
    signature, = struct.unpack_from("<I", image, 1580)
    require((version, length, ramdisk, signature) == (4, HEADER_SIZE, 0, 0),
            "Expected SM-A055M boot v4 with empty ramdisk and signature fields")
    require(64 <= kernel_size <= len(image) - PAGE and image[PAGE:PAGE + 2] == b"\x1f\x8b",
            "Expected one gzip kernel")
    normalized = image[:8] + bytes(4) + image[12:PAGE]
    require(hashlib.sha256(normalized).hexdigest() == HEADER_SHA256,
            "Boot header differs from A055MUBUGDZB2 outside kernel_size")
    return kernel_size


def unpack_candidate(image, expected="minimal"):
    require(expected in NATIVE_PROFILES, "Only native non-UART profiles can be packaged")
    size = check_header(image)
    end = PAGE + size
    require(len(image) == end + (-size) % PAGE and not any(image[end:]),
            "Unexpected boot padding or trailing data")
    decoder = zlib.decompressobj(zlib.MAX_WBITS + 16)
    try:
        firmware = decoder.decompress(image[PAGE:end], FD_SIZE + 1)
    except zlib.error as error:
        raise ValueError("Corrupt boot gzip payload") from error
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "Oversized, truncated or concatenated gzip stream")
    require(inspect_fd(firmware).profile == expected, f"Expected the {expected} firmware profile")
    return firmware


def build_image(stock, firmware, expected="minimal"):
    check_stock(stock)
    check_header(stock)
    require(expected in NATIVE_PROFILES and inspect_fd(firmware).profile == expected,
            f"Expected the native {expected} profile without UART")
    payload = gzip.compress(firmware, compresslevel=9, mtime=0)
    header = bytearray(stock[:PAGE])
    struct.pack_into("<I", header, 8, len(payload))
    image = bytes(header) + payload + bytes((-len(payload)) % PAGE)
    require(unpack_candidate(image, expected) == firmware, "Boot round trip failed")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-boot", type=Path, required=True)
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", choices=NATIVE_PROFILES, default="minimal")
    args = parser.parse_args()
    try:
        image = build_image(args.stock_boot.read_bytes(), args.firmware.read_bytes(), args.profile)
    except ValueError as error:
        parser.error(str(error))
    with args.output.open("xb") as file:
        file.write(image)
    print(f"Unsigned boot v4 image, {len(image)} bytes, SHA-256 {hashlib.sha256(image).hexdigest()}")


if __name__ == "__main__":
    main()
