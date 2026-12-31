"""Check the offline Shell test logs before publishing a link summary."""

import argparse
import hashlib
from itertools import product
import json
from pathlib import Path
import subprocess

from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES

TREES = ("stock", "synthetic")
SHAPES = ("mblocks", "ranks", "contiguous")
LEVELS = (1, 2)
IMPORTS = ["A05PlanHs400", "A05QualifyHs200", "A05QualifyStrobe", "CompareMem", "CopyMem", "ZeroMem"]


def check(valid, message):
    if not valid:
        raise ValueError(message)


def summarize(logs, firmware):
    images, objects = {}, {}
    vectors = strobe = cmd21 = None
    boots = controls = 0
    check(set(firmware) == {"RELEASE", "DEBUG"}, "Missing a build")
    for mode, fd in firmware.items():
        fd = fd.resolve(strict=True)
        info = inspect_fd(fd.read_bytes())
        check(info.profile == "qemu-shell" and info.profile not in NATIVE_PROFILES and
              fd.parent.parent.name == mode + "_GCC", "Expected the diskless lab Shell")
        images[mode] = info.sha256
        obj = fd.parent.parent / "AARCH64/A05Pkg/Library/A05StrobeLib/A05StrobeLib/OUTPUT/LinkSim.obj"
        objects[mode] = hashlib.sha256(obj.read_bytes()).hexdigest()
        symbols = subprocess.check_output(["aarch64-linux-gnu-gcc-nm", "-u", obj], text=True)
        check(sorted(line.split()[-1] for line in symbols.splitlines()) == IMPORTS,
              "Unexpected external imports in the link coordinator")

        def read(name):
            report = json.loads((logs / (name + ".json")).read_bytes())
            check(report["profile"] == info.profile and report["hardware_test"] is False and
                  report["fd_sha256"] == info.sha256, "Mismatched profile or FD in " + name)
            return report

        link = read("vectors-" + mode)
        check(link["mode"] == mode + "_GCC" and (vectors is None or vectors == link["vectors"]),
              "The link vectors disagree")
        vectors = link["vectors"]
        check(sum(vectors["groups"].values()) == vectors["cases"] == vectors["success"] + vectors["rejected"]
              and vectors["groups"]["pll_failed_return"] == 26, "Incomplete link tests")

        for tree in TREES:
            report = read(f"strobe-{mode}-{tree}")
            check(report["mode"] == mode + "_GCC" and (strobe is None or strobe == report["vectors"]) and
                  (cmd21 is None or cmd21 == report["cmd21"]), "Inconsistent tuning tests")
            strobe, cmd21 = report["vectors"], report["cmd21"]
            check(sorted((r["shape"], r["el"]) for r in report["shell"]) == sorted(product(SHAPES, LEVELS)),
                  "Missing Shell boot or duplicate")
            for item in report["shell"]:
                check((item["link_steps"], item["link_faults"], item["pll_link_steps"], item["pll_link_faults"],
                       item["disks"], item["repetitions"]) == (31, 7, 35, 1, 0, 2), "Unexpected Shell result")
                boots += 1
            for shape in SHAPES:
                ram = read(f"ram-{mode}-{tree}-{shape}")
                check(ram["allocation_test_only"] is True and ram["ram_shape"] == shape and
                      ram["window_crc32"] == "7DC8F87F" and ram["link_rehearsals_per_test_boot"] == 3 and
                      sorted(r["entry_el"] for r in ram["runs"]) == list(LEVELS), "RAM test mismatch")
                for item in ram["runs"]:
                    check(item["maps_equal_to_control"] is True and item["disks"] == 0 and
                          item["verified_bytes"] == 99 * 2**20 and item["rejected_request"] == 1200 and
                          item["error"] == "EFI_CRC_ERROR", "Bad RAM workload or control")
                    controls += 1

    check(boots == controls == 24, "Expected 24 combinations")
    return dict(hardware_test=False, profile="qemu-shell", firmware=images, link_sim_obj_sha256=objects,
                trees=TREES, shapes=SHAPES, levels=LEVELS, link_sim_imports=IMPORTS, vectors_per_binary=vectors,
                steps=31, pll_steps=35, cmd21_probes=392, strobe_probes=104, page_bytes=4096,
                cmd21_vectors_per_binary=cmd21["cases"], strobe_vectors_per_binary=strobe["cases"],
                shell_boots=boots, link_exercises_per_shell_boot=2, simulated_failure_cases_per_exercise=8,
                ram=dict(workload_boots=controls, control_boots=controls, exercises_per_workload_boot=3,
                         verified_bytes_per_workload=99 * 2**20, window_crc32="7DC8F87F",
                         maps_equal_to_control=True, rejected_request=1200),
                total_diskless_boots=boots + 2 * controls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--debug", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(summarize(args.logs, {"RELEASE": args.release, "DEBUG": args.debug}), indent=2))
    except (OSError, ValueError, KeyError, IndexError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
