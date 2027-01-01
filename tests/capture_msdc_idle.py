"""Read counters and inactive DMA registers of a paused LABM0002 test via QMP."""

import argparse
import json
from pathlib import Path
import time

from qemu_monitor import monitor
from summarize_windows_msdc import collect, require, snapshot_counters, validate

LAB = 0x0BA00000
# No RXDATA (0x1c). Reading that port consumes data.
OFFSETS = {
    "tag": 0xF8,
    "commands": 0xE0,
    "cfg": 0,
    "irq": 0x0C,
    "fifo": 0x14,
    "desc": 0x90,
    "control": 0x98,
    "status": 0x9C,
}
COUNTERS = {
    "CMD17": 0xE4,
    "CMD18": 0xE8,
    "read_bytes_mod32": 0xEC,
    "errors": 0xF0,
    "ntfs_sectors": 0xF4,
    "ntfs_requests": 0xFC,
}


def sample(command, word, report):
    def read():
        require(command("query-status")["status"] == "paused", "Pause the lab VM first")
        result = {}
        for field, offset in OFFSETS.items():
            result[field] = word(LAB + offset)
            if field == "tag":
                require(result[field] == 0x41305744, "Expected the Windows read DMA fixture")
        counts = {key: word(LAB + off) for key, off in COUNTERS.items()}
        # One EXT_CSD command. Everything else is a sector read or write.
        counts.update(
            cmd=result["commands"],
            irq=result["irq"],
            CMD24_25=result["commands"] - 1 - counts["CMD17"] - counts["CMD18"],
        )
        return counts, result

    raw, regs = read()
    require(
        (raw, regs) == read() and command("query-status")["status"] == "paused", "Inconsistent paused VM"
    )
    idle = snapshot_counters(raw, report["last_logged"])
    validate(dict(report, idle=idle, dma_idle=regs))
    return raw, regs


def capture(folder, endpoint):
    report = collect(folder, expect_dma=True)
    require("idle" not in report and "audit" not in report, "Use a fresh trace from a paused VM")
    args = json.loads((folder / "args.json").read_text())
    require(
        endpoint.is_absolute() and endpoint.is_socket() and args.count("-qmp") == 1,
        "Missing QMP endpoint",
    )
    index = args.index("-qmp") + 1
    require(args[index : index + 1] == [f"unix:{endpoint},server=on,wait=off"], "Wrong QMP endpoint")
    with monitor(None, endpoint, time.monotonic()) as (command, word):
        raw, regs = sample(command, word, report)
    for name, data in (("counters.json", raw), ("dma-idle.json", regs)):
        with (folder / name).open("x") as out:
            print(json.dumps(data, indent=2), file=out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--qmp", type=Path, required=True)
    args = parser.parse_args()
    capture(args.folder, args.qmp)
    print("Idle DMA confirmed in two consistent samples")
