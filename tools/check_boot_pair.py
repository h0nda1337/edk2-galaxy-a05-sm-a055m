"""Compare a local boot-only pair to the exact stock image and the tested FD."""

import argparse
import hashlib
from pathlib import Path

from boot_target import check_pit, read_target
from inspect_fd import inspect_fd, require
from package_boot_tar import read_boot_only
from package_boot_v4 import NATIVE_PROFILES, PAGE, check_stock, unpack_candidate


def verify_pair(stock, firmware, diagnostic_tar, restore_tar, profile="minimal"):
    check_stock(stock)
    require(read_boot_only(restore_tar) == stock, "Rollback boot.img differs from the original")
    image = read_boot_only(diagnostic_tar)
    require(image[:8] == stock[:8] and image[12:PAGE] == stock[12:PAGE],
            "The diagnostic changed additional header bytes")
    require(unpack_candidate(image, profile) == firmware, "The TAR contains a different FD")
    return inspect_fd(firmware)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-boot", type=Path, required=True)
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--restore", type=Path, required=True)
    parser.add_argument("--profile", choices=NATIVE_PROFILES, default="minimal")
    parser.add_argument("--pit", action="append", type=Path, default=[],
                        help="Check a local factory or saved SM-A055M PIT. Repeat for multiple files.")
    parser.add_argument("--serial", help="Also read Android properties and partition links via ADB")
    parser.add_argument("--adb", default="adb", help="ADB binary. WSL can use adb.exe.")
    args = parser.parse_args()
    try:
        diagnostic = args.diagnostic.read_bytes()
        restore = args.restore.read_bytes()
        result = verify_pair(args.stock_boot.read_bytes(), args.firmware.read_bytes(),
                             diagnostic, restore, args.profile)
        tables = []
        storage = result.profile.startswith("emmc-")
        for path in args.pit:
            with path.open("rb") as file:
                tables.append(check_pit(file.read(16385), storage=storage))
        battery = read_target(args.adb, args.serial, storage=storage) if args.serial is not None else None
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f"Verified two local single-member archives, profile {result.profile}.")
    print("FD SHA-256", result.sha256)
    for name, data in [("Diagnostic", diagnostic), ("Restore", restore)]:
        print(name, "TAR SHA-256", hashlib.sha256(data).hexdigest())
    if tables:
        print(f"Local PITs: {tables.count('factory')} factory, {tables.count('saved')} saved. "
              "55 matching entries. boot.img: partition 35, sector 1102032, 65536 sectors (32 MiB).")
    if battery is not None:
        print(f"ADB: Android booted, SM-A055M TCE A055MUBUGDZB2 unlocked, battery {battery}%. "
              "Links 34-38 match. No partition data or live sizes read.")
        if storage:
            print("ADB: internal MSDC0 and links for super (44) and userdata (50) match.")
    print("Read-only checks. No flash, reboot or verification of the installed boot contents.")


if __name__ == "__main__":
    main()
