"""Audit the read-only A05 One UI system control. No ADB or device nodes."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zlib

from android_read_report import CANDIDATE, TIMES, median_rows
from check_emmc_sample import (BUILD, CHUNK, HEADER, LINEAR, PAGE, RAW, SKIP,
                               SPARSE_SIZE, exact, random_pages, require)

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs/results/android-system-read.jsonl"
FIRST = 758784
WINDOW = 65536 * PAGE
SYSTEM_BYTES = 4570267648
SUPER_LBA = 1490944
SYSTEM_LBA = SUPER_LBA + 2048
WINDOW_SHA256 = "77f7ed89ad79696514e746d50064ba814d28ae0122070f77628ee32ac1304634"
SNAPSHOT_SHA256 = "d2e7b09ece842996479b974f735e91a0926d918c26b0d7c770e7ed80663ccc6a"
CRC = ("cdf9ab85", "d9c49855")
FIELDS = {"round", "size", "wall_ns", "crc32", "system", "super", "ns"}


def extents():
    """Keep the Android reader and the offline map on one list of files."""
    reader = (ROOT / "tools/a05_system_read.c").read_text(encoding="utf-8")
    driver = ROOT / "A05Pkg/Drivers/A05Dxe"
    verify = (driver / "Verify.c").read_text()
    layout = (driver / "ReadTest.h").read_text()
    require("#define WINDOW_LBA         (SUPER_LBA + 2048U + 2964U * 2048U)" in layout and
            all(f"#define {key}_CRC  0x{crc.upper()}U" in verify
                for key, crc in zip(("SEQ", "RND"), CRC)), "Driver and Android control disagree")
    rows = re.findall(r'^    \{(\d+), (\d+), "([A-Za-z]+)"\},$', reader, re.M)
    require(len(rows) == 5 and f"#define START_PAGE {FIRST}U" in reader and
            all(f"0x{crc}U" in reader for crc in CRC), "Unexpected reader constants")
    regions = [(int(p), int(n), f"/system/priv-app/{s}/{s}.apk") for p, n, s in rows]
    require(all(p + n // PAGE <= q for (p, n, _), (q, _, _) in zip(regions, regions[1:])),
            "Overlapping EROFS extents")
    return regions


def mapping():
    regions = extents()
    pages = list(random_pages())
    require(len(pages) == len(set(pages)) == 256, "Unexpected page sequence")
    hits = [0] * len(regions)
    for i, (page, count) in enumerate([(0, LINEAR // PAGE)] + [(p, 1) for p in pages]):
        selection = [k for k, (p, n, _) in enumerate(regions)
                     if p <= FIRST + page and FIRST + page + count <= p + n // PAGE]
        require(len(selection) == 1, "Missing or ambiguous factory page")
        if i:
            hits[selection[0]] += 1
    return hits


def snapshot(window):
    require(len(window) == WINDOW and hashlib.sha256(window).hexdigest() == WINDOW_SHA256,
            "Wrong 256 MiB system window")
    data = window[:LINEAR] + b"".join(window[p * PAGE:(p + 1) * PAGE] for p in random_pages())
    require(hashlib.sha256(data).hexdigest() == SNAPSHOT_SHA256 and
            tuple(f"{zlib.crc32(d):08x}" for d in (data[:LINEAR], data[LINEAR:])) == CRC,
            "Unexpected system snapshot")
    return data


def system_sample(path):
    """Extract just the control window from the local factory sparse super."""
    require(path.is_file() and path.stat().st_size == SPARSE_SIZE, "Wrong sparse super length")
    start = FIRST + (SYSTEM_LBA - SUPER_LBA) // 8
    limit = start + WINDOW // PAGE
    with path.open("rb") as f:
        require(HEADER.unpack(exact(f, HEADER.size)) ==
                (0xED26FF3A, 1, 0, 28, 12, PAGE, 2252800, 140, 0), "Bad sparse header")
        block = 0
        data = bytearray()
        for _ in range(140):
            kind, reserved, count, size = CHUNK.unpack(exact(f, CHUNK.size))
            require(kind in (RAW, SKIP) and not reserved and 0 < count <= 2252800 - block and
                    size == CHUNK.size + (count * PAGE if kind == RAW else 0), "Bad sparse chunk")
            pos = f.tell()
            lo, hi = max(start, block), min(limit, block + count)
            if lo < hi:
                require(kind == RAW, "Hole in control window")
                f.seek(pos + (lo - block) * PAGE)
                data.extend(exact(f, (hi - lo) * PAGE))
            block += count
            if block >= limit:
                break
            f.seek(pos + size - CHUNK.size)
    return snapshot(bytes(data))


def check_system(image, dumper):
    require(image.is_file() and image.stat().st_size == SYSTEM_BYTES, "Wrong system length")
    with image.open("rb") as f:
        f.seek(FIRST * PAGE)
        data = snapshot(exact(f, WINDOW))
    for page, size, path in extents():
        info = subprocess.check_output([dumper, "-e", "--path=" + path, str(image.resolve())],
                                       text=True, timeout=30)
        m = re.search(r"^\s*0:\s*0\.\.\s*(\d+)\s*\|\s*(\d+)\s*:\s*(\d+)\.\.\s*(\d+)\s*\|\s*(\d+)",
                      info, re.M)
        length, start = size // PAGE * PAGE, page * PAGE
        require(f"Size: {size} " in info and m and
                tuple(map(int, m.groups())) == (length, length, start, start + length, length),
                f"Wrong factory extent for {path}")
    return data


def summarize(samples):
    require(len(samples) == 9, "Expected three complete control rounds")
    rows = []
    for i, s in enumerate(samples):
        pattern, size, count = CANDIDATE[i % 3]
        require(type(s) is dict and set(s) == FIELDS and
                all(type(s[k]) is int for k in ("round", "size", "wall_ns")) and
                (s["round"], s["size"]) == (1 + i // 3, size), "Wrong row or order")
        require(s["crc32"] == CRC[int(pattern == "random")], "Wrong system CRC")
        ns = s["ns"]
        require(type(ns) is list and len(ns) == count and
                all(type(n) is int and n > 0 for n in ns) and
                sum(ns) <= s["wall_ns"] < 60_000_000_000, "Invalid request times")
        for layer in ("system", "super"):
            counters = s[layer]
            require(type(counters) is list and len(counters) == 4 and
                    all(type(n) is int and n >= 0 for n in counters) and
                    counters[1:] == [size * count // 512, 0, 0] and
                    0 < counters[0] <= counters[1] and (layer != "system" or counters[0] == count),
                    f"Unexpected {layer} traffic")
        values = sorted(ns)
        ranks = (1, *((count * p + 99) // 100 for p in (50, 95, 99)), count)
        rows.append({k: v for k, v in s.items() if k != "ns"} |
                    {"pattern": pattern, "count": count, "read_ns": sum(ns),
                     **{k: values[r - 1] for k, r in zip(TIMES, ranks)}})
    return {"model": "SM-A055M", "build": BUILD, "profile": "android-system-control",
            "source": "One UI, EROFS, O_DIRECT pread", "queue_depth": 1, "goal_reference": False,
            "window_first_lba_factory": SYSTEM_LBA + FIRST * (PAGE // 512),
            "window_bytes": WINDOW, "window_sha256": WINDOW_SHA256,
            "snapshot_sha256": SNAPSHOT_SHA256, "seed_per_round": 8191,
            "random_pages_per_extent": mapping(), "untimed_snapshot_bytes": LINEAR + 2**20,
            "untimed_reference_bytes_per_round": PAGE,
            "verified_timed_bytes": sum(r["size"] * r["count"] for r in rows),
            "counters": ["reads_completed", "sectors_read", "inflight_before", "inflight_after"],
            "median_of_rounds": median_rows(rows, CANDIDATE), "samples": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, nargs="?", default=SAMPLES)
    parser.add_argument("--super", type=Path, help="local A055MUBUGDZB2 sparse super.img")
    parser.add_argument("--system", type=Path, help="local extracted system.img")
    parser.add_argument("--dump-erofs", default="dump.erofs")
    args = parser.parse_args()
    try:
        samples = [json.loads(line) for line in args.jsonl.read_text(encoding="utf-8").splitlines()]
        result = summarize(samples)
        if args.super:
            system_sample(args.super)
        if args.system:
            check_system(args.system, args.dump_erofs)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
