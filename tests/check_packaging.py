"""Local A055M boot round trip and intentional corruption tests without USB access."""

import argparse
import gzip
from pathlib import Path
import struct
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_boot_pair import verify_pair
from inspect_fd import FD_SIZE, FV_IMAGE, FV_OFFSET, LZMA, SEC, inspect_fd
from package_boot_tar import build_tar, read_boot_only
from package_boot_v4 import NATIVE_PROFILES, PAGE, build_image, unpack_candidate


def changed(data, offset):
    out = bytearray(data)
    out[offset] ^= 1
    return bytes(out)


def reject(name, test, *args):
    try:
        test(*args)
    except ValueError:
        print("Rejected", name)
    else:
        raise RuntimeError(f"Unexpectedly accepted {name}")


def check(stock, firmware, others):
    image = build_image(stock, firmware)
    diagnostic = build_tar(image)
    backup = build_tar(stock)
    result = verify_pair(stock, firmware, diagnostic, backup)
    if build_tar(build_image(stock, firmware)) != diagnostic or build_tar(stock) != backup:
        raise RuntimeError("Unstable TAR output")
    print("Reproducible diagnostic and rollback, FD SHA-256", result.sha256)

    reject("wrong stock boot", build_image, changed(stock, -1), firmware)
    reject("modified rollback", verify_pair, stock, firmware, diagnostic, changed(backup, 1536))
    reject("swapped archives", verify_pair, stock, firmware, backup, diagnostic)
    reject("different tested file", verify_pair, stock, changed(firmware, -1), diagnostic, backup)
    reject("foreign boot header", unpack_candidate, changed(image, 120))
    reject("changed trailer", unpack_candidate, changed(image, -1))
    reject("bad gzip", unpack_candidate, changed(image, PAGE + 12))
    reject("TAR checksum", read_boot_only, changed(diagnostic, 110))
    reject("short TAR", read_boot_only, diagnostic[:512 + len(image)])
    other = tarfile.TarInfo("userdata.img").tobuf()
    reject("extra member", read_boot_only, diagnostic[:512 + len(image)] + other + bytes(1024))
    reject("other partition", read_boot_only, other + bytes(1024))
    link = tarfile.TarInfo("boot.img")
    link.type = tarfile.SYMTYPE
    link.linkname = "other"
    reject("symbolic link", read_boot_only, link.tobuf() + bytes(1024))

    payload = image[PAGE:PAGE + struct.unpack_from("<I", image, 8)[0]]
    for description, stream in (
        ("multiple gzip streams", payload + gzip.compress(b"extra")),
        ("truncated gzip", payload[:-1]),
        ("excessive expansion", gzip.compress(bytes(FD_SIZE + 1))),
    ):
        header = bytearray(image[:PAGE])
        struct.pack_into("<I", header, 8, len(stream))
        reject(description, unpack_candidate, bytes(header) + stream + bytes(-len(stream) % PAGE))

    # The decompressor in SEC has a copy of the same GUID in its data.
    # Mutate the actual guided section, then check SEC bytes independently.
    guided = firmware.index(LZMA.bytes_le, firmware.index(FV_IMAGE.bytes_le, FV_OFFSET))
    reject("different SEC code", verify_pair, stock, changed(firmware, FV_OFFSET + 0x2000),
           diagnostic, backup)
    for name, index in (
        ("missing entry", 0), ("invalid branch", 4), ("wrong Image size", 16),
        ("foreign profile", 64), ("services mislabel", 69), ("extra code", 200),
        ("FV checksum", FV_OFFSET + 50), ("FFS checksum", firmware.index(SEC.bytes_le) + 16),
        ("wrong TE", firmware.index(b"VZd\xaa", FV_OFFSET)),
        ("wrong compression", guided),
        ("damaged compressed data", guided + 60),
        ("unexpected data after FV files", -1),
    ):
        reject(name, inspect_fd, changed(firmware, index))
    reject("UART profile", build_image, stock, changed(firmware, 71))
    for candidate in others:
        data = candidate.read_bytes()
        report = inspect_fd(data)
        reject(report.profile, build_image, stock, data)
        if report.profile in NATIVE_PROFILES:
            profile = report.profile
            boot = build_image(stock, data, profile)
            archive = build_tar(boot, profile)
            verify_pair(stock, data, archive, backup, profile)
            reject(f"{profile} relabeled as minimal", inspect_fd, data[:69] + bytes(1) + data[70:])
            if profile.startswith("emmc-"):
                reject(f"{profile} transfer method changed", inspect_fd, changed(data, 69))
                for label in range(6, 16):
                    if data[69] != label:
                        reject(f"{profile} with label {label}", inspect_fd, data[:69] + bytes([label]) + data[70:])
                reject(f"{profile} virtual EL", inspect_fd, changed(data, 70))
                reject(f"{profile} UART", inspect_fd, changed(data, 71))
            for other in NATIVE_PROFILES:
                if other != profile:
                    reject(f"{profile} as {other}", build_tar, boot, other)
                    reject(f"{profile} in {other} pair", verify_pair, stock, data, archive, backup, other)
        elif report.profile.startswith("qemu-"):
            reject("explicit virtual profile", build_image, stock, data, report.profile)
            if report.profile == "qemu-overlap":
                for label in (*range(6, 13), 14, 15):
                    reject(f"virtual overlap with label {label}", inspect_fd, data[:69] + bytes([label]) + data[70:])
    print("All local packaging checks passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("minimal", type=Path)
    parser.add_argument("other_profiles", nargs="*", type=Path)
    args = parser.parse_args()
    check(args.stock.read_bytes(), args.minimal.read_bytes(), args.other_profiles)


if __name__ == "__main__":
    main()
