"""Compare a local boot-only pair to the exact stock image and the tested FD."""

import argparse
import hashlib
from pathlib import Path

from inspect_fd import inspect_fd, require
from package_boot_tar import read_boot_only
from package_boot_v4 import PAGE, check_stock, unpack_candidate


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
    parser.add_argument("--profile", choices=("minimal", "board"), default="minimal")
    args = parser.parse_args()
    diagnostic = args.diagnostic.read_bytes()
    restore = args.restore.read_bytes()
    try:
        result = verify_pair(args.stock_boot.read_bytes(), args.firmware.read_bytes(),
                             diagnostic, restore, args.profile)
    except ValueError as error:
        parser.error(str(error))
    print(f"Local files only. Verified two single-member archives, profile {result.profile}.")
    print("FD SHA-256", result.sha256)
    for name, data in [("Diagnostic", diagnostic), ("Restore", restore)]:
        print(name, "TAR SHA-256", hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
