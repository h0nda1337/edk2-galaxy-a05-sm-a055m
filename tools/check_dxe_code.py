"""Compare executable sections of an A05 diagnostic with a known lab run.

This is a reproducibility check. It never replaces the full FD and TAR hashes
used by check_boot_pair, and never changes an image.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct

from inspect_fd import FV_OFFSET, files, inspect_fd, require, unpack_dxe


def text_info(image, te=False):
    if te:
        count = image[4]
        offset = 40
        delta = struct.unpack_from("<H", image, 6)[0] - offset
    else:
        pe = struct.unpack_from("<I", image, 60)[0]
        require(pe + 24 <= len(image), "Short PE header")
        count = struct.unpack_from("<H", image, pe + 6)[0]
        optional = struct.unpack_from("<H", image, pe + 20)[0]
        require(optional >= 112, "Short PE32+ optional header")
        offset = pe + 24 + optional
        delta = 0

    end = offset + count * 40
    require(count and end <= len(image) and delta >= 0, "Invalid section table")
    executable = []
    for pos in range(offset, end, 40):
        name, virtual_size, rva, size, raw, flags = struct.unpack_from("<8s4I12xI", image, pos)
        if flags & 0x20000000:
            start = raw - delta
            require(name == b".text\0\0\0" and raw == rva and 0 < virtual_size <= size
                    and end <= start and start + size <= len(image), "Invalid executable section")
            code = image[start:start + size]
            executable.append({"rva": rva, "bytes": size, "sha256": hashlib.sha256(code).hexdigest()})
    require(len(executable) == 1, "Expected one executable section per image")
    return executable[0]


def inspect_code(data, profile="minimal"):
    firmware = inspect_fd(data)
    require(profile in ("minimal", "emmc-read", "emmc-dma", "emmc-clock", "emmc-gpt", "emmc-verify", "emmc-crc", "emmc-system", "qemu-overlap", "emmc-observe", "emmc-pll", "emmc-reopen", "emmc-tail", "emmc-rescan", "qemu-scsi", "qemu-crosscheck") and firmware.profile == profile,
            "Expected the selected diagnostic without UART")
    sec, dxe = list(files(data[FV_OFFSET:]))
    result = {"A05Sec": text_info(sec[2][1][2], te=True)}
    for _, _, sections in files(unpack_dxe(dxe[2]), inner=True):
        name = next(p for tag, _, p in sections if tag == 0x15).decode("utf-16le").removesuffix("\0")
        result[name] = text_info(next(p for tag, _, p in sections if tag == 0x10))
    return {"profile": firmware.profile, "fd_sha256": firmware.sha256,
            "sec_entry": firmware.sec_entry, "text_sections": result}


def compare(measured, reference):
    for field in ("profile", "sec_entry", "text_sections"):
        require(measured[field] == reference[field], f"Different {field}")
    return measured["fd_sha256"] == reference["fd_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("--profile", choices=("minimal", "emmc-read", "emmc-dma", "emmc-clock", "emmc-gpt", "emmc-verify", "emmc-crc", "emmc-system", "qemu-overlap", "emmc-observe", "emmc-pll", "emmc-reopen", "emmc-tail", "emmc-rescan", "qemu-scsi", "qemu-crosscheck"), default="minimal")
    parser.add_argument("--reference", type=Path, help="Previously measured JSON report")
    args = parser.parse_args()
    try:
        report = inspect_code(args.firmware.read_bytes(), args.profile)
        if args.reference:
            reference = json.loads(args.reference.read_text(encoding="utf-8"))
            report["full_fd_matches"] = compare(report, reference)
            report["text_matches"] = True
    except (OSError, KeyError, TypeError, ValueError, struct.error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
