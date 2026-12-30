"""Compare one stock SM-A055M boot log to the public LK overlay, without writes to the phone."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "tests" / "fixtures" / "a05m-lk.dtso"
BUILD = "A055MUBUGDZB2"
KERNEL = 0x40080000
TREE = 0x4bc80000
PREFIX = "/proc/device-tree/"
NUMBER = r"(0x[0-9a-fA-F]{1,16})"
TAG = re.compile(r"\bSYSTEM_LAST_KMSG(?:_[A-Za-z0-9]{1,18}){0,5}\b")
BANK = re.compile(r"mblock\[(\d{1,3})\]\.start:\s*" + NUMBER + r", size:\s*" + NUMBER + r"[ \t]*$", re.M)
RESERVED = re.compile(r"mblock_reserve-R\[(\d{1,3})\]\.start:\s*" + NUMBER +
                      r", size:\s*" + NUMBER + r" map:([01]) name:([A-Za-z0-9_-]{1,64})[ \t]*$", re.M)


@dataclass(frozen=True)
class Handoff:
    banks: tuple
    reservations: tuple
    initrd: tuple
    display: tuple


def require(test, reason):
    if not test:
        raise ValueError(reason)


def reference():
    """Read cells from the compiled overlay, independently of the kernel log."""
    node = "/fragment@0/__overlay__"
    with tempfile.TemporaryDirectory() as tmp:
        dtbo = Path(tmp) / "a05.dtbo"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtbo, OVERLAY], check=True)

        def fdt(option, path, *args):
            return subprocess.check_output(["fdtget", *option, dtbo, node + path, *args],
                                           text=True).split()

        def cells(path, key):
            return bytes(int(value, 16) for value in fdt(["-t", "bx"], path, key))

        banks = tuple(struct.iter_unpack(">QQ", cells("/memory", "reg")))
        reservations = {}
        for name in fdt(["-l"], "/reserved-memory"):
            match = re.fullmatch(r"mblock-(\d+)-([A-Za-z0-9_-]+)", name)
            if not match:
                continue
            path = "/reserved-memory/" + name
            start, size = struct.unpack(">QQ", cells(path, "reg"))
            index = int(match[1]) - 1
            require(index not in reservations, "Duplicate overlay reservation")
            reservations[index] = (start, size, "no-map" not in fdt(["-p"], path), match[2])
        require(sorted(reservations) == list(range(24)), "Unexpected LK overlay reservations")
        ordered = tuple(reservations[i] for i in range(len(reservations)))
        initrd = tuple(int.from_bytes(cells("/chosen", "linux,initrd-" + key), "big")
                       for key in ("start", "end"))
        tag = struct.unpack("<QIII40s", cells("/chosen", "atag,videolfb"))
        display = (*tag[:4], tag[4].rstrip(b"\0").decode("ascii"))
    return Handoff(banks, ordered, initrd, display)


def parse(text):
    """Require a single complete boot. Never combine truncated logs from different reboots."""
    text = text.replace("\r", "")

    def one(pattern):
        values = re.findall(pattern + r"[ \t]*$", text, re.M)
        require(len(values) == 1, "Missing or repeated LK handoff field")
        return values[0]

    kernel, start, size = one(r"booting linux @ " + NUMBER + r", ramdisk @ " + NUMBER + r" \((\d{1,10})\)")
    jump = one(r"\[LK\]jump to K64 " + NUMBER)
    require(int(kernel, 16) == int(jump, 16) == KERNEL, "Unexpected LK kernel address")
    initrd = (int(start, 16), int(start, 16) + int(size))
    fields = []
    for name in ("fb_base", "islcmfound", "fps", "vram"):
        fields.append(int(one(r"videolfb - " + name + r"[ \t]*=[ \t]*(0x[0-9a-fA-F]{1,16}|\d{1,10})"), 0))
    panel = one(r"videolfb - lcmname[ \t]*=[ \t]*([A-Za-z0-9_-]{1,39})")
    banks = BANK.findall(text)
    reserved = RESERVED.findall(text)
    for entries, count, marker in ((banks, 21, "mblock["), (reserved, 24, "mblock_reserve-R[")):
        require(text.count(marker) == count and
                [int(entry[0]) for entry in entries] == list(range(count)),
                "Missing, out-of-order or repeated LK memory entries")
    banks = tuple((int(a, 16), int(n, 16)) for _, a, n in banks)
    reservations = tuple((int(a, 16), int(n, 16), mapped == "1", name)
                         for _, a, n, mapped, name in reserved)
    require((TREE, 0x80000, True, "dtb_addr_mrdump") in reservations, "Unexpected DTB reservation")
    require((fields[0], fields[3], False, "framebuffer") in reservations,
            "LK video values and the framebuffer reservation disagree")
    return Handoff(banks, reservations, initrd, (*fields, panel))


def check_nodes(report, listing):
    """Compare paths, lengths and no-map flags. Android need not expose the properties' bytes."""
    expected = {"chosen/atag,videolfb": 60, "chosen/linux,initrd-start": 4, "chosen/linux,initrd-end": 4}
    for index, (_, _, mapped, name) in enumerate(report.reservations, 1):
        parent = f"reserved-memory/mblock-{index}-{name}/"
        expected[parent + "reg"] = 16
        if not mapped:
            expected[parent + "no-map"] = 0
    actual = {}
    for line in listing.splitlines():
        length, path = line.split(maxsplit=1)
        require(path.startswith(PREFIX) and path[len(PREFIX):] not in actual,
                "Unexpected or duplicate device-tree path")
        actual[path[len(PREFIX):]] = int(length)
    require(actual == expected, "Live device-tree property names or sizes differ from the fixture")


def collect(adb, serial):
    def shell(command):
        result = subprocess.run([adb, "-s", serial, "shell", command], capture_output=True, timeout=20)
        require(result.returncode == 0, "ADB read failed. Check the selected connection and permissions.")
        return result.stdout.decode("utf-8", errors="replace").strip()

    for key, value in (("ro.product.model", "SM-A055M"), ("ro.product.device", "a05m"),
                       ("ro.build.version.incremental", BUILD), ("ro.bootimage.build.version.incremental", BUILD),
                       ("ro.boot.dtb_idx", "0"), ("ro.boot.dtbo_idx", "0"), ("sys.boot_completed", "1")):
        require(shell("getprop " + key) == value, "Unexpected device or boot state: " + key)
    tags = TAG.findall(shell("dumpsys dropbox | grep SYSTEM_LAST_KMSG"))
    require(len(tags) == 1, "Need exactly one retained boot log. Use --log for an individual local record.")
    log = shell("dumpsys dropbox --print " + tags[0])
    listing = shell('stat -c "%s %n" /proc/device-tree/chosen/atag,videolfb '
                    '/proc/device-tree/chosen/linux,initrd-* /proc/device-tree/reserved-memory/mblock-*/reg '
                    '/proc/device-tree/reserved-memory/mblock-*/no-map')
    return log, listing


def compare(observed, expected):
    for field in ("banks", "reservations", "initrd", "display"):
        require(getattr(observed, field) == getattr(expected, field), "Mismatch in " + field)
    return {
        "reference": BUILD,
        "nonempty_banks": sum(size != 0 for _, size in observed.banks),
        "declared_bytes": sum(size for _, size in observed.banks),
        "reservations": len(observed.reservations),
        "no_map": sum(not item[2] for item in observed.reservations),
        "kernel_jump": hex(KERNEL),
        "dtb_reservation": hex(TREE),
        "ramdisk_bytes": observed.initrd[1] - observed.initrd[0],
        "framebuffer_base": hex(observed.display[0]),
        "framebuffer_bytes": observed.display[3],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--serial", help="ADB target. Reads one retained stock boot log and DT node metadata.")
    source.add_argument("--log", type=Path, help="Local text containing exactly one stock LK boot.")
    parser.add_argument("--adb", default="adb", help="ADB binary. WSL can use adb.exe.")
    args = parser.parse_args()
    try:
        if args.log:
            log, nodes = args.log.read_text(encoding="utf-8-sig", errors="replace"), None
        else:
            log, nodes = collect(args.adb, args.serial)
        observed = parse(log)
        result = compare(observed, reference())
        if nodes is not None:
            check_nodes(observed, nodes)
        print(json.dumps({**result, "live_node_metadata_checked": nodes is not None}, indent=2))
    except ValueError as error:
        parser.error(str(error))
    except (OSError, subprocess.SubprocessError):
        parser.error("Could not read input. Check ADB, dtc, fdtget and the selected file or device.")


if __name__ == "__main__":
    main()
