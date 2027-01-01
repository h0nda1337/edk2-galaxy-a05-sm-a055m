"""Verify the virtual board's code and ACPI templates, independently of Windows."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import re
from check_dxe_code import text_info
from inspect_fd import FV_OFFSET, FV_IMAGE, SEC, check_entry, files, require, unpack_dxe


def images(data):
    require(len(data) == 3 * 1024 * 1024, "Bad FD size")
    require(data[64:72] == b"A05P\x01\x04\0\0", "Expected the isolated QEMU lab profile")
    volume = data[FV_OFFSET:]
    sec, dxe = list(files(volume))
    require(sec[:2] == (SEC, 3) and dxe[:2] == (FV_IMAGE, 11), "Unexpected outer firmware")
    check_entry(volume, sec[2])
    result = {"A05Sec": text_info(sec[2][1][2], te=True)}
    for _, _, sections in files(unpack_dxe(dxe[2]), inner=True):
        name = next(p for tag, _, p in sections if tag == 0x15).decode("utf-16le").removesuffix("\0")
        require(name not in result, "Duplicate module")
        result[name] = text_info(next(p for tag, _, p in sections if tag == 0x10))
    require(
        len(result) == 33
        and {"A05Bds", "DiskIoDxe", "PartitionDxe", "AcpiTableDxe", "Fat"} <= set(result),
        "Missing virtual boot modules",
    )
    return result


def parse_table(data, signature):
    expected = {b"FACP": (276, 6), b"GTDT": (104, 3), b"APIC": (724, 5)}
    require(
        len(data) >= 36 and data[:4] == signature and data[10:24] == b"A05LABVIRTUAL ",
        "Wrong ACPI template",
    )
    size, rev = struct.unpack_from("<IB", data, 4)
    require(
        size == len(data)
        and not sum(data) % 256
        and (
            (size, rev) == expected[signature]
            if signature in expected
            else signature == b"DSDT" and rev == 2
        ),
        "ACPI length, checksum or revision",
    )
    if signature == b"APIC":
        require(
            struct.unpack_from("<BBHIQIB", data, 44) == (12, 24, 0, 0, 0x0C000000, 0, 3),
            "Virtual GIC distributor",
        )
        for i in range(8):
            pos = 68 + 80 * i
            require(
                struct.unpack_from("<BBHIIIII", data, pos) == (11, 80, 0, i, i, 1, 0, 23)
                and struct.unpack_from("<I", data, pos + 56) == (25,)
                and struct.unpack_from("<Q", data, pos + 68) == (i * 256,),
                "Virtual GICC affinity or interrupts",
            )
        require(
            struct.unpack_from("<BBHQI", data, 708) == (14, 16, 0, 0x0C040000, 0x200000),
            "Virtual GIC redistributor",
        )
    elif signature == b"FACP":
        require(
            struct.unpack_from("<I", data, 112) == (1 << 20,)
            and struct.unpack_from("<H", data, 129) == (1,)
            and data[45] == 8
            and data[131] == 3
            and not any(data[132:148]),
            "Expected hardware-reduced PSCI SMC template",
        )
    elif signature == b"GTDT":
        require(
            struct.unpack_from("<8I", data, 48) == (29, 2, 30, 2, 27, 2, 26, 2)
            and data[36:44] == data[80:88] == b"\xff" * 8
            and not any(data[44:48]) and not any(data[88:]),
            "Incorrect timer description",
        )
    return dict(bytes=len(data), revision=rev, sha256=hashlib.sha256(data).hexdigest())


def templates(section, model):
    require(model in ("readonly", "overlay"), "Unknown interface")
    result = {}
    for signature in (b"DSDT", b"FACP", b"APIC", b"GTDT"):
        offsets = [
            m.start() - 10
            for m in re.finditer(b"A05LABVIRTUAL ", section)
            if m.start() >= 10 and section[m.start() - 10 : m.start() - 6] == signature
        ]
        require(len(offsets) == 1, "Missing or duplicate ACPI table")
        at = offsets[0]
        (size,) = struct.unpack_from("<I", section, at + 4)
        data = section[at : at + size]
        result[signature.decode("ascii")] = parse_table(data, signature)
        if signature == b"DSDT":
            name = b"LABM0002" if model == "overlay" else b"LABM0001"
            resource = b"\x86\x09\x00\x01" + struct.pack("<II", 0x0BA00000, 4096)
            require(
                data.count(name) == data.count(b"LABM000") == data.count(resource) == 1
                and data.count(b"ACPI0007") == 8
                and b"PNP0A08" not in data
                and b"PNP0A03" not in data,
                "Incorrect synthetic namespace",
            )
    return result


def inspect(data, model):
    info = images(data)
    _, dxe = list(files(data[FV_OFFSET:]))
    return dict(text_sections=info, acpi=templates(unpack_dxe(dxe[2]), model))


def audit(readonly, overlay):
    a, b = inspect(readonly, "readonly"), inspect(overlay, "overlay")
    require(
        [k for k in a["text_sections"] if a["text_sections"][k] != b["text_sections"].get(k)]
        # The original runs use different SOURCE_DATE_EPOCH values in VirtualRealTimeClockLib.
        == ["RealTimeClock", "A05Bds"],
        "Unexpected model-specific module",
    )
    require([k for k in a["acpi"] if a["acpi"][k] != b["acpi"][k]] == ["DSDT"], "Unexpected ACPI delta")
    return dict(
        hardware_test=False,
        firmware_sha256=dict(
            readonly=hashlib.sha256(readonly).hexdigest(), overlay=hashlib.sha256(overlay).hexdigest()
        ),
        readonly=a,
        overlay=b,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--readonly", type=Path, required=True)
    cli.add_argument("--overlay", type=Path, required=True)
    cli.add_argument("--reference", type=Path)
    args = cli.parse_args()
    try:
        report = audit(args.readonly.read_bytes(), args.overlay.read_bytes())
        if args.reference:
            ref = json.loads(args.reference.read_bytes())
            require(
                all(ref[key] == report[key] for key in ("hardware_test", "readonly", "overlay")),
                "Different executable sections or ACPI templates",
            )
            report = dict(code_and_acpi_match=True, firmware_sha256=report["firmware_sha256"])
        print(json.dumps(report, indent=2))
    except (KeyError, IndexError, OSError, ValueError, struct.error, StopIteration) as exc:
        cli.error(str(exc))
