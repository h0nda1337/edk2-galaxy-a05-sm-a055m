"""Read-only audit of the closed, three-image Windows LABM0002 QCOW2 fixture.

The paths and hashes for the two immutable inputs must come from the local
lab inventory. This tool takes no device, mount, raw image or repair option.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
from uuid import UUID
from zlib import crc32

SECTOR = 512
CLUSTER = 65536
MIB = 1 << 20
SECTORS = 122142720
SIZE = SECTORS * SECTOR
GUID = UUID("24dc4765-a959-4375-ab24-0c0cdd812c49").bytes_le
VOLUMES = (
    (
        "c12a7328-f81f-11d2-ba4b-00a0c93ec93b",
        "5631b49c-d1b7-4066-9021-59ddabfa7e6a",
        2048,
        534527,
        "EFI System",
    ),
    (
        "e3c9e316-0b5c-4db8-817d-f92df00215ae",
        "0abd5231-7008-44d0-bf35-fc1991b54e91",
        534528,
        567295,
        "Microsoft reserved",
    ),
    (
        "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",
        "c52415f2-91dd-45ee-aba5-f69f9e0b88bf",
        567296,
        50898943,
        "Windows",
    ),
)
NTFS_FIRST = VOLUMES[2][2] * SECTOR
GAP_START = (VOLUMES[2][3] + 1) * SECTOR
GAP_END = SIZE - MIB
GUARDS = ((0, MIB, "primary_mib"), (534528 * SECTOR, 16 * MIB, "msr"), (GAP_END, MIB, "secondary_mib"))
MARKER = 4096


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def stamp(p):
    st = p.stat()
    require(
        p.suffix == ".qcow2" and p.resolve(strict=True) == p and p.is_file() and st.st_nlink == 1,
        "Expected an ordinary QCOW2 file with a single link per layer",
    )
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def digest(p):
    result = sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(4 * MIB), b""):
            result.update(block)
    return result.hexdigest()


def check_container(p, parent):
    """Match the lab header and literal backing path before passing files to qemu-img."""
    with p.open("rb") as f:
        raw = f.read(CLUSTER)
    require(len(raw) == CLUSTER, "Short QCOW2 header")
    magic, version, offset, length, bits, size, crypt = struct.unpack_from(">4sIQIIQI", raw)
    require(
        (magic, version, bits, size, crypt) == (b"QFI\xfb", 3, 16, SIZE, 0), "Wrong virtual geometry"
    )
    count, snapshots, incompatible, compatible, auto, order, hlen = struct.unpack_from(
        ">IQQQQII", raw, 60
    )
    require(
        (count, snapshots, incompatible, compatible, auto, order) == (0, 0, 0, 0, 0, 4)
        and hlen in (104, 112),
        "Unsupported QCOW2 flags or snapshots",
    )
    if parent is None:
        require(not offset and not length, "Unexpected backing file")
    else:
        name = os.fsencode(parent)
        require(
            hlen + 16 <= offset <= CLUSTER - length
            and length == len(name)
            and raw[offset : offset + length] == name,
            "Expected the specified local QCOW2 parent",
        )
        require(raw[hlen : hlen + 13] == b"\xe2y*\xca\0\0\0\5qcow2", "Missing QCOW2 backing format")


def image_json(action, p):
    return json.loads(
        subprocess.check_output(
            ["qemu-img", action, "-f", "qcow2", "--output=json", p], stderr=subprocess.PIPE
        )
    )


def container_info(p, parent):
    meta = image_json("info", p)
    name = str(parent) if parent is not None else None
    require(
        meta["format"] == "qcow2"
        and meta["cluster-size"] == CLUSTER
        and meta["virtual-size"] == SIZE
        and meta.get("backing-filename") == meta.get("full-backing-filename") == name
        and meta.get("backing-filename-format") == ("qcow2" if parent else None)
        and not any(meta.get(k) for k in ("encrypted", "dirty-flag", "snapshots")),
        "Unexpected QCOW2 chain",
    )
    flags = meta["format-specific"]["data"]
    require(
        "data-file" not in flags
        and not any(flags.get(k) for k in ("corrupt", "extended-l2", "lazy-refcounts")),
        "Unsupported QCOW2 feature",
    )
    report = image_json("check", p)
    require(
        report.get("check-errors") == 0 and not report.get("corruptions") and not report.get("leaks"),
        "Failed QCOW2 integrity check",
    )


def data_at(p, offset, length):
    require(
        0 <= offset <= SIZE - length
        and offset % SECTOR == length % SECTOR == 0
        and 0 < length <= 16 * MIB,
        "Invalid lab range",
    )
    # Give qemu-img a bounded view of a QCOW2 file. Never interpret a
    # sector offset as a count or materialize the rest of the guest disk.
    source = dict(
        driver="raw",
        offset=offset,
        size=length,
        file=dict(driver="qcow2", file=dict(driver="file", filename=str(p))),
    )
    with tempfile.TemporaryDirectory(prefix="a05-lab-audit-") as tmp:
        raw = Path(tmp) / "slice"
        subprocess.run(
            ["qemu-img", "dd", "-O", "raw", "if=json:" + json.dumps(source), f"of={raw}"],
            check=True,
            capture_output=True,
        )
        require(raw.is_file() and raw.stat().st_size == length, "Short or oversized QCOW2 read")
        return raw.read_bytes()


def header(b, backup):
    loc = SECTORS - 1 if backup else 1
    fields = struct.unpack_from("<8sIIIIQQQQ16sQIII", b)
    require(
        fields[:3] == (b"EFI PART", 0x10000, 92)
        and fields[3] == crc32(b[:16] + bytes(4) + b[20:92])
        and fields[4:-1]
        == (0, loc, SECTORS - loc, 34, SECTORS - 34, GUID, SECTORS - 33 if backup else 2, 128, 128)
        and b[92:] == bytes(420),
        "Invalid GPT header or identity",
    )
    return fields[-1]


def check_gpt(head, end):
    require(
        len(head) == 34 * SECTOR
        and len(end) == 33 * SECTOR
        and head[510:512] == b"\x55\xaa"
        and head[446] == 0
        and head[450] == 0xEE
        and struct.unpack_from("<II", head, 454) == (1, SECTORS - 1)
        and head[462:510] == bytes(48),
        "Protective MBR or GPT length",
    )
    primary = header(head[512:1024], False)
    backup = header(end[-512:], True)
    table = head[1024:]
    require(table == end[:-512] and primary == backup == crc32(table), "GPT array disagreement")
    for i, (kind, identity, first, last, label) in enumerate(VOLUMES):
        expected = struct.pack(
            "<16s16sQQQ72s",
            UUID(kind).bytes_le,
            UUID(identity).bytes_le,
            first,
            last,
            0,
            label.encode("utf-16le"),
        )
        require(table[128 * i : 128 * i + 128] == expected, "Wrong partition, name or bounds")
    require(not any(table[384:]), "Extra GPT entries")


def check_ntfs(start, end):
    require(
        len(start) == SECTOR
        and start == end
        and start[3:11] == b"NTFS    "
        and start[510:] == b"\x55\xaa"
        and struct.unpack_from("<HB", start, 11) == (512, 8)
        and struct.unpack_from("<Q", start, 40)[0] == (GAP_START - NTFS_FIRST) // SECTOR - 1,
        "NTFS boot sector, size or backup",
    )


def markers(first, last):
    require(
        first == b"\xa5" * MARKER + bytes(CLUSTER - MARKER)
        and last == bytes(CLUSTER - MARKER) + b"\x5a" * MARKER,
        "Wrong guard clusters",
    )


def coverage(rows, levels):
    """Check *all* mapped and unmapped extents, including zero overrides."""
    require(levels in (1, 2), "Invalid overlay depth")
    cursor = 0
    owned = {"esp_bytes": 0, "ntfs_bytes": 0, "other_bytes": 0}
    middle = 0
    for row in rows:
        offset, n, depth = row["start"], row["length"], row["depth"]
        require(
            all(type(x) is int for x in (offset, n, depth))
            and offset == cursor
            and n > 0
            and offset % CLUSTER == n % CLUSTER == 0
            and 0 <= depth <= levels
            and offset + n <= SIZE,
            "Discontinuous map, wrong cluster boundary or depth",
        )
        cursor += n
        if depth < levels:
            if MIB <= offset < cursor <= 534528 * SECTOR:
                key = "esp_bytes"
            elif NTFS_FIRST <= offset < cursor <= GAP_START:
                key = "ntfs_bytes"
            else:
                raise ValueError("An overlay supplies bytes outside the ESP and NTFS")
            if not depth:
                owned[key] += n
        lo = max(offset, GAP_START + CLUSTER)
        hi = min(cursor, GAP_END - CLUSTER)
        if hi > lo:
            require(row.get("zero") is True, "Unverified blocks between guard clusters")
            middle += hi - lo
    require(
        cursor == SIZE and middle == GAP_END - GAP_START - 2 * CLUSTER and owned["ntfs_bytes"] > 0,
        "Incomplete guest map or empty OS overlay",
    )
    return owned


def audit(base, prepared, active, base_hash, prep_hash):
    paths = tuple(Path(p).absolute() for p in (base, prepared, active))
    base, prepared, active = paths
    for ref in (base_hash, prep_hash):
        require(re.fullmatch("[0-9a-f]{64}", ref), "Expected lowercase SHA-256")
    before = tuple(map(stamp, paths))
    require(len(set(paths)) == 3, "Layers must be distinct")
    chain = tuple(zip(paths, (None, base, prepared)))
    for path, parent in chain:
        check_container(path, parent)
    require(digest(base) == base_hash and digest(prepared) == prep_hash, "Immutable input changed")
    for path, parent in chain:
        container_info(path, parent)
    staging = coverage(image_json("map", prepared), 1)
    owned = coverage(image_json("map", active), 2)
    checked = {}
    for start, size, name in GUARDS:
        a = data_at(active, start, size)
        require(a == data_at(base, start, size), "Change in " + name)
        if name == "primary_mib":
            head = a[: 34 * 512]
        if name == "secondary_mib":
            end = a[-33 * 512 :]
        checked[name] = sha256(a).hexdigest()
    check_gpt(head, end)
    check_ntfs(data_at(active, NTFS_FIRST, 512), data_at(active, GAP_START - 512, 512))
    markers(data_at(active, GAP_START, CLUSTER), data_at(active, GAP_END - CLUSTER, CLUSTER))
    child = digest(active)
    require(before == tuple(map(stamp, paths)), "Image changed during inspection")
    return dict(
        virtual_bytes=SIZE,
        gpt_primary_and_backup=True,
        ntfs_backup=True,
        sentinel_offsets=[GAP_START, GAP_END - MARKER],
        sentinel_bytes_each=MARKER,
        gap=dict(
            offset=GAP_START,
            bytes=GAP_END - GAP_START,
            mib=(GAP_END - GAP_START) // MIB,
            boundary_clusters=2,
            guaranteed_zero_between_clusters=GAP_END - GAP_START - 2 * CLUSTER,
        ),
        cluster_integrity=True,
        sourced_from_preparation=staging,
        sourced_from_active_overlay=owned,
        equal_to_base=checked,
        cow_sha256=child,
        prep_sha256=prep_hash,
        base_sha256=base_hash,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "prepared", "active"):
        cli.add_argument("--" + name, type=Path, required=True)
    for name in ("base-hash", "prep-hash"):
        cli.add_argument("--" + name, required=True)
    args = cli.parse_args()
    try:
        print(json.dumps(audit(**vars(args)), indent=2))
    except (OSError, ValueError, KeyError, TypeError, struct.error, subprocess.SubprocessError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    main()
