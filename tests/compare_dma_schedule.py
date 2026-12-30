"""Compare instruction counts at fixed virtual second-half DMA completion intervals.

Both binaries execute under the same instrumented QEMU machine. No time or
speed value here is a measurement or prediction of the physical eMMC.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from check_phone_storage import SYSTEM_SHA256
from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES

CHECK = Path(__file__).with_name("check_phone_storage.py")
DELAYS = (0, 256, 1024, 4096, 16384, 32768, 131072)
PROFILES = ("emmc-system", "qemu-overlap")


def compare_run(data, info, delay):
    if (data["hardware_test"] is not False or data["firmware_sha256"] != info.sha256 or
            data["profile"] != info.profile or data["factory_snapshot_sha256"] != SYSTEM_SHA256):
        raise ValueError("Unmatched lab images or samples")
    if [c["level"] for c in data["cases"]] != [1, 2]:
        raise ValueError("Missing exception level")
    outputs = []
    for case in data["cases"]:
        work = case["estimated_guest_instructions"]
        if (case["case"] != "ok" or case["result"] != "read" or
                (case["dma_starts"], case["dma_stops"], case["window_requests"]) != (1668, 1668, 2053) or
                [row["size"] for row in work] != [1048576, 131072, 4096] or
                any(not 0 < row["p50"] <= row["p95"] for row in work)):
            raise ValueError("The QD1 workload did not complete")
        model = case.get("completion_model")
        if delay:
            if (not model or model["interval"] != delay or model["pairs"] != 48 or model["polls"] < 96
                    or not 0 < model["second_poll_min"] <= model["second_poll_max"]):
                raise ValueError("Missing paired DMA notifications")
        elif model is not None:
            raise ValueError("Unexpected DMA notification delay")
        outputs.append(dict(work=work, completion=model))
    if outputs[0] != outputs[1]:
        raise ValueError(f"Inconsistent EL1 and EL2 estimates at {delay}: {outputs}")
    return outputs[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--dtb", type=Path, required=True, help="Factory board tree with overlay 0")
    parser.add_argument("--super-image", type=Path, required=True)
    parser.add_argument("--a05-emulator", type=Path, required=True)
    args = parser.parse_args()
    paths = (args.baseline, args.experiment)
    info = [inspect_fd(path.read_bytes()) for path in paths]
    if tuple(i.profile for i in info) != PROFILES or info[1].profile in NATIVE_PROFILES:
        parser.error("Expected emmc-system followed by QEMU-only qemu-overlap")
    rows = []
    with tempfile.TemporaryDirectory() as temp:
        for delay in DELAYS:
            results = {}
            for path, fd in zip(paths, info, strict=True):
                runs = []
                for name, tree in (("synthetic", []), ("factory", [args.dtb])):
                    report = Path(temp) / f"{fd.profile}-{delay}-{name}.json"
                    command = [sys.executable, CHECK, path, *tree, "--super-image", args.super_image,
                               "--a05-emulator", args.a05_emulator, "--case", "ok", "--profile", fd.profile,
                               "--icount", "--pair-delay", str(delay), "--report", report]
                    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, timeout=120)
                    runs.append(compare_run(json.loads(report.read_bytes()), fd, delay))
                if runs[0] != runs[1]:
                    raise ValueError(f"Inconsistent trees for {fd.profile} at {delay}")
                results[fd.profile] = runs[0]
            rows.append(dict(interval=delay, **results))
            print(f"Verified interval {delay} in both profiles, trees and levels", file=sys.stderr)
    result = dict(hardware_test=False, method="QEMU TCG icount shift=0, guest instruction estimates only",
                  profiles={i.profile: i.sha256 for i in info}, factory_snapshot_sha256=SYSTEM_SHA256,
                  trees=["synthetic", "factory"], levels=[1, 2], runs_verified=len(rows)*8, rows=rows)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
