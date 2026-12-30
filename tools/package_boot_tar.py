"""Put one Galaxy A05 Android boot v4 image in an Odin AP tar."""

import argparse
import hashlib
import io
from pathlib import Path
import tarfile

from inspect_fd import require
from package_boot_v4 import NATIVE_PROFILES, STOCK_SIZE, check_stock, unpack_candidate


def read_boot_only(archive):
    """Accept a single regular boot.img, no extensions or hidden second archive."""
    require(1536 <= len(archive) <= STOCK_SIZE + 10240 and len(archive) % 512 == 0,
            "Invalid boot-only TAR length")
    try:
        item = tarfile.TarInfo.frombuf(archive[:512], "ascii", "strict")
    except (tarfile.HeaderError, UnicodeError) as error:
        raise ValueError("Invalid TAR header") from error
    require(archive[:100] == b"boot.img" + bytes(92) and item.name == "boot.img"
            and item.type == tarfile.REGTYPE and not item.linkname and 0 < item.size <= STOCK_SIZE,
            "Expected one regular boot.img")
    end = 512 + item.size
    require(end + (-item.size) % 512 + 1024 <= len(archive) and not any(archive[end:]),
            "Truncated TAR or unexpected additional TAR data")
    return archive[512:end]


def build_tar(image, expected="minimal"):
    if len(image) == STOCK_SIZE:
        check_stock(image)
    else:
        unpack_candidate(image, expected)
    member = tarfile.TarInfo("boot.img")
    member.size = len(image)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        archive.addfile(member, io.BytesIO(image))
    result = output.getvalue()
    require(read_boot_only(result) == image, "TAR round trip failed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", choices=NATIVE_PROFILES, default="minimal")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".tar":
        parser.error("--output must end in .tar")
    image = args.boot.read_bytes()
    try:
        result = build_tar(image, args.profile)
    except ValueError as error:
        parser.error(str(error))
    with args.output.open("xb") as file:
        file.write(result)
    print(f"{args.output}: boot.img, {len(image)} bytes, SHA-256 {hashlib.sha256(image).hexdigest()}")


if __name__ == "__main__":
    main()
