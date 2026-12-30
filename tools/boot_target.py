"""Check the saved SM-A055M partition table and Android links without opening a block device."""

import hashlib
import re
import struct
import subprocess

from inspect_fd import require
from package_boot_v4 import STOCK_SIZE

# Specific to the A05M_EUR_OPEN.pit shipped in CSC_OWO_A055MOWOGDZB2.
# The saved USB captures have a different trailer after the 55 entries.
HEADER = struct.Struct("<II8s8sI")
ENTRY = struct.Struct("<9I32s32s32s")
TABLE_END = HEADER.size + 55 * ENTRY.size
FACTORY_SHA256 = "b7ffa3038a02617ddee6f26ea36f23e5076978ef57d2fb90d28927827d6e3fa0"
TABLE_SHA256 = "cbf2ad3b30f8a0b500266f62250f1c56766e2c4de07361a8fc862ae09cf0fc5a"
SIZES = {"persist": 98304, "boot": 65536, "vendor_boot": 131072, "init_boot": 16384, "recovery": 157696}
PARTITIONS = dict(zip(SIZES, range(34, 39), strict=True))
READ_LAYOUT = {"super": (44, 1490944, 18022400), "userdata": (50, 21979136, 0)}
TARGET = {
    "ro.product.model": "SM-A055M", "ro.product.device": "a05m",
    "ro.build.PDA": "A055MUBUGDZB2", "ro.bootimage.build.version.incremental": "A055MUBUGDZB2",
    "ro.boot.sales_code": "TCE", "ro.boot.flash.locked": "0",
    "ro.boot.vbmeta.device_state": "unlocked", "sys.boot_completed": "1",
}


def check_pit(raw, *, storage=False):
    """Accept only the pinned factory PIT or its observed padded layout."""
    factory = len(raw) == 7800
    require(factory or (len(raw) == 16384 and not any(raw[7800:])), "Unexpected PIT length or padding")
    require(HEADER.unpack_from(raw) == (0x12349876, 55, b"COM_TAR2", b"MTK6765\0", 0),
            "Unexpected A05 PIT header")
    rows = list(ENTRY.iter_unpack(raw[HEADER.size:TABLE_END]))
    start = 1003728
    for name, number in PARTITIONS.items():
        row = rows[3 + number]
        require(row[2] == number and row[9] == name.encode().ljust(32, b"\0")
                and row[5:7] == (start, SIZES[name]), "Unexpected PIT entry for " + name)
        if name == "boot":
            require(row[10] == b"boot.img".ljust(32, b"\0") and row[6] * 512 == STOCK_SIZE,
                    "PIT boot image or partition length does not match stock")
        start += row[6]
    if storage:
        for name, (number, first, length) in READ_LAYOUT.items():
            row = rows[3 + number]
            require(row[2] == number and row[9] == name.encode().ljust(32, b"\0")
                    and row[5:7] == (first, length), "Unexpected storage PIT entry for " + name)
    require(hashlib.sha256(raw[:TABLE_END]).hexdigest() == TABLE_SHA256, "Different PIT layout")
    if factory:
        require(hashlib.sha256(raw).hexdigest() == FACTORY_SHA256, "Unknown factory PIT")
    return "factory" if factory else "saved"


def read_target(adb, serial, *, storage=False):
    """Run only fixed read commands on the explicitly selected A05."""
    require(re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", serial) is not None, "Invalid ADB target")

    def read(command):
        try:
            result = subprocess.run([adb, "-s", serial, "shell", command],
                                    capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            raise ValueError("Timed out reading the selected ADB target") from None
        require(result.returncode == 0, "ADB read failed. Check the selected device and permissions.")
        return result.stdout.decode("utf-8", errors="replace").strip()

    for key, value in TARGET.items():
        require(read("getprop " + key) == value, "Unexpected device or boot state for " + key)
    links = PARTITIONS.copy()
    if storage:
        devices = [x.strip() for x in read("getprop ro.boot.boot_devices").split(",")]
        require("11230000.mmc" in devices, "Unexpected internal storage controller")
        links.update({name: fields[0] for name, fields in READ_LAYOUT.items()})
    for name, number in links.items():
        require(read("readlink -f /dev/block/by-name/" + name) == f"/dev/block/mmcblk0p{number}",
                "Unexpected Android partition link for " + name)
    battery = read("dumpsys battery")
    levels = re.findall(r"^[ \t]*level:[ \t]*([0-9]{1,3})[ \t]*\r?$", battery, re.M)
    scales = re.findall(r"^[ \t]*scale:[ \t]*([0-9]{1,3})[ \t]*\r?$", battery, re.M)
    require(len(levels) == 1 and scales == ["100"] and int(levels[0]) <= 100,
            "Missing or ambiguous battery reading")
    return int(levels[0])
