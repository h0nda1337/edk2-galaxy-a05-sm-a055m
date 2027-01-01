"""Interpret one complete P16 handoff panel. Does not communicate with the phone."""

import argparse
import json
from pathlib import Path
import re

from inspect_fd import require
from read_emmc_photo import read_lines
from confirm_panel_samples import confirm

OK = "DMA TO PIO 64K OK GPT BOTH OK READ ONLY"
# Step is the last read attempted. A failed check never validates later stages.
CHECKS = {
    "HANDOFF STATE": (0,), "HANDOFF PIO": (0,), "CARD CHANGED": (1,),
    "PRIMARY CHANGED": (2,), "ARRAY CHANGED": (3,),
    "TAIL SIGNATURE": (4,), "TAIL HEADER": (4,), "TAIL CRC": (4,),
    "TAIL GEOMETRY": (4,), "TAIL RANGE": (4,), "TAIL ARRAY": (5,),
    "SAMPLE CHANGED": (6,), "FINAL STATE": (6,), "PLL CHANGED": (6,),
    "PLL INVALID": (6,), "PLL SOURCE": (6,), "HOST RESTORE": (6,),
    "RESTORE INCOMPLETE": (6,), "PIO RANGE": tuple(range(6)),
    "PIO TRANSFER": tuple(range(1, 7)), OK: (6,)
}


def parse(lines):
    require(isinstance(lines, list) and len(lines) == 4 and
            all(isinstance(line, str) for line in lines), "Expected four P16 lines")
    top = re.fullmatch(r"A05P16 (OK|STOP) R([0-6]) F([0-7]) BACK([01]) EL([12]) N([1-9][0-9]{1,2}) Z(0|92|512)", lines[0])
    host = re.fullmatch(r"S([0-9A-F]{8}) E([0-9A-F]{8}) I([0-9A-F]{8}) T([0-9A-F]{8})", lines[1])
    low = re.fullmatch(r"P([0-9A-F]{8}) ([0-9A-F]{8}) ([0-9A-F]{8}) B([1-9][0-9]?) "
                       r"M([1-9][0-9]{0,4}) W(0|[1-9][0-9]{0,2}) A([0-9A-F]{8})", lines[2])
    require(top and host and low, "Incomplete P16 state")
    step, fault, restored, el, count, tail = map(int, top.groups()[1:])
    bus, irq, iocon, event = (int(s, 16) for s in host.groups())
    banks, ram, spare = map(int, low.groups()[3:6])
    base = int(low[7], 16)
    reason = lines[3]
    passed = top[1] == "OK"
    require(50 <= count <= 128 and step in CHECKS.get(reason, ()) and
            passed == (reason == OK) and bool(fault) == (reason == "PIO TRANSFER"), "Inconsistent P16 verdict")
    require(banks <= 32 and 64 + spare <= ram <= 16384, "Invalid RAM inventory")
    require((not spare and not base) or
            (spare > 0 and not base % 4096 and 0x4e000000 <= base and
             base + spare * 2**20 <= 0x6a000000), "Invalid candidate interval")
    if step or passed:
        require(bus & 0x30000 == 0x20000 and not irq, "Unexpected initial bus state")
    has_size = step > 4 or step == 4 and reason in ("TAIL CRC", "TAIL GEOMETRY", "TAIL RANGE", "PIO RANGE")
    require(bool(tail) == has_size, "Unexpected secondary header size")
    if passed:
        require(restored and not event, "Incomplete host restoration")
    if reason in ("HOST RESTORE", "RESTORE INCOMPLETE"):
        require(not restored, "Contradictory host status")
    return dict(profile="emmc-reopen", verdict=top[1], detail=reason, last_step=step, reader_fault=fault,
                host_fields_restored=bool(restored), exception_level=el, primary_slots=count,
                secondary_header_bytes=tail or None, secondary_header_crc_ok=reason in
                ("TAIL GEOMETRY", "TAIL RANGE") or step >= 5,
                primary_rechecked=step >= 4, secondary_array_attempted=step >= 5,
                sample_64k_verified=passed, full_handoff=passed, card_write_commands=0,
                bus=f"{bus:08X}", interrupt_enable=f"{irq:08X}", iocon=f"{iocon:08X}",
                last_event=f"{event:08X}", patch=list(low.groups()[:3]), banks=banks,
                declared_mib=ram, candidate_mib=spare, candidate_base=f"{base:08X}",
                measured_read_metrics=None)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("transcript", type=Path)
    cli.add_argument("--photo", type=Path, help="Optional private photograph with calibrated JSON transcript")
    args = cli.parse_args()
    try:
        lines = read_lines(args.transcript)
        info = parse(lines)
        if args.photo:
            source = json.loads(args.transcript.read_text(encoding="utf-8-sig"))
            info["optical_check"] = confirm(args.photo, source["grid"], lines)
            require(info["optical_check"] == source["optical_check"], "Photograph sample totals changed")
    except (ImportError, OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        cli.error(str(exc))
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
