"""Check the A05P11 sample against a local A055MUBUGDZB2 super image.

The CLI prints only geometry and checksums. The QEMU runner can also use
the returned 17 MiB snapshot inside its private temporary directory.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import tarfile
import zipfile
import zlib

BUILD = "A055MUBUGDZB2"
SPARSE_SIZE = 8057398956
PAGE = 4096
LINEAR = 16 * 2**20
RAW, SKIP = 0xCAC1, 0xCAC3
HEADER = struct.Struct("<IHHHHIIII")
CHUNK = struct.Struct("<HHII")
WINDOW_SHA256 = "d11e7ef88c691ccd079715333d7f23302329470454e84aa8ffc26887d43f50f2"
SNAPSHOT_SHA256 = "990f9224e900bdc169272458ff15335cd246e789491fe4c35b59496156b426b7"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def random_pages():
    page = 8191
    for _ in range(256):
        page = (page * 1664525 + 1013904223) % 65536
        yield page


def exact(stream, length):
    data = stream.read(length)
    require(len(data) == length, "Truncated sparse image")
    return data


def chunk(stream, expected_kind, blocks):
    kind, reserved, n, length = CHUNK.unpack(exact(stream, CHUNK.size))
    size = blocks * PAGE if expected_kind == RAW else 0
    # Accept the bounded layout from this AP only. Never fabricate bytes
    # from a DONT_CARE region, nor allocate based on a supplied length.
    require((kind, reserved, n, length) == (expected_kind, 0, blocks, CHUNK.size + size),
            "Unexpected sparse chunk or hole in the test window")
    return exact(stream, size)


def sample(stream):
    header = HEADER.unpack(exact(stream, HEADER.size))
    require(header == (0xED26FF3A, 1, 0, 28, 12, PAGE, 2252800, 140, 0),
            "Wrong sparse super geometry")
    chunk(stream, RAW, 1)
    chunk(stream, RAW, 66)
    chunk(stream, SKIP, 189)
    pages = list(random_pages())
    require(len(set(pages)) == 256, "Unexpected repeated random page")
    digest = hashlib.sha256()
    result = bytearray(LINEAR + PAGE * len(pages))
    for block in range(4):
        data = chunk(stream, RAW, 16384)
        digest.update(data)
        if block == 0:
            result[:LINEAR] = data[:LINEAR]
        for i, page in enumerate(pages):
            if page // 16384 == block:
                src = page % 16384 * PAGE
                dst = LINEAR + i * PAGE
                result[dst:dst + PAGE] = data[src:src + PAGE]
    require(digest.hexdigest() == WINDOW_SHA256, "Wrong 256 MiB factory window")
    require(hashlib.sha256(result).hexdigest() == SNAPSHOT_SHA256, "Wrong page selection or order")
    return result


def load_sample(path):
    require(path.is_file(), "Use a regular local sparse image or Samsung firmware ZIP")
    if path.suffix.lower() != ".zip":
        require(path.stat().st_size == SPARSE_SIZE, "Unexpected sparse file length")
        with path.open("rb") as file:
            return sample(file)

    import lz4.frame
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.startswith(f"AP_{BUILD}_") and n.endswith(".tar.md5")]
        require(len(names) == 1, "Expected the matching AP archive")
        with archive.open(names[0]) as ap, tarfile.open(fileobj=ap, mode="r|", bufsize=2**20) as tar:
            for member in tar:
                if member.name == "super.img.lz4":
                    require(member.isfile() and member.size == 4957639107, "Wrong super member")
                    with tar.extractfile(member) as packed, lz4.frame.open(packed, "rb") as file:
                        return sample(file)
    raise ValueError("No super.img.lz4 in AP")


def report(data):
    require(len(data) == 17 * 2**20 and hashlib.sha256(data).hexdigest() == SNAPSHOT_SHA256,
            "Unexpected sample")
    pages = list(random_pages())
    tags = {"linear_16MiB": f"{zlib.crc32(data[:LINEAR]):08x}",
            "random_1MiB": f"{zlib.crc32(data[LINEAR:]):08x}"}
    source = (Path(__file__).resolve().parents[1] / "A05Pkg/Drivers/A05Dxe/Verify.c").read_text()
    for expr, key in (("Snapshot, LINEAR_BYTES", "linear_16MiB"),
                      ("Snapshot + LINEAR_BYTES, SIZE_1MB", "random_1MiB")):
        name = "SEQ_CRC" if key == "linear_16MiB" else "RND_CRC"
        require(f"CalculateCrc32 ({expr}) != {name}" in source and
                f"#define {name}  0x{tags[key].upper()}U" in source,
                f"Driver and factory sample disagree for {key}")
    return {"build": BUILD, "model": "SM-A055M", "hardware_test": False, "profile": "emmc-crc",
            "scope": "Factory window only. No device data, no authentication or speed claim.",
            "super_first_lba": 1490944, "window_first_lba": 1490944 + 2048, "sector_bytes": 512,
            "window_bytes": 256 * 2**20, "window_sha256": WINDOW_SHA256, "window_chunks": 4,
            "page_bytes": PAGE, "random_pages": len(pages),
            "distinct_pages": len(set(range(LINEAR // PAGE)) | set(pages)),
            "snapshot_bytes": len(data), "snapshot_sha256": SNAPSHOT_SHA256, "crc32": tags}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="super.img (Android sparse) or firmware ZIP with lz4 installed")
    args = parser.parse_args()
    try:
        result = report(load_sample(args.image))
    except (OSError, ValueError, ImportError, RuntimeError, EOFError, tarfile.TarError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
