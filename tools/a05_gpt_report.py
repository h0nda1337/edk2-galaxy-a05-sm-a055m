"""Decode a four-line SM-A055M A05P9/P10/P11/P12 status panel, without opening any disk."""

import argparse
import json
from pathlib import Path
import re

FAILURES = (
    "revision", "header_size", "reserved", "my_lba", "alternate_lba",
    "first_usable", "last_usable", "entry_array_lba", "entry_count", "entry_size",
    "entry_array_end", "header_crc", "header_extension", "lba_above_32_bits",
)
HEX = r"([0-9A-F]{8})"


def identity(line):
    header = re.fullmatch(r"A05 EMMC ([0-9]{8,10}) ([0-9]{1,4}\.[0-9]) GIB "
                          r"(LEGACY|HS|HS200|HS400) (PIO|DMA) QD1 T([0-9A-F]{2}) V(0[0-7])((?: [CF]33| S99)? X3)?", line)
    if not header:
        raise ValueError("Expected an A05P9/P10/P11/P12 eMMC header")
    sectors, gib, mode, method, kind, variant, rounds = header.groups()
    sectors = int(sectors)
    tenths = (sectors * 10 + 2**20) >> 21
    if not 21979136 + 34 <= sectors <= 0xffffffff or gib != f"{tenths // 10}.{tenths % 10}":
        raise ValueError("Invalid A05P9/P10/P11/P12 sector count or capacity")
    if (method == "DMA") != bool(rounds) or (method == "PIO" and variant != "00"):
        raise ValueError("Invalid A05P9/P10/P11/P12 phase")
    device = int(kind, 16)
    return dict(method=method, timing=mode, sectors=sectors, bytes=sectors * 512, device_type=kind,
                hs200_advertised=bool(device & 0x30), hs400_advertised=bool(device & 0xc0),
                hs200_1v8_advertised=bool(device & 0x10), hs400_1v8_advertised=bool(device & 0x40),
                payload_compared_bytes=33 * 2**20 if rounds in (" C33 X3", " F33 X3", " S99 X3") else None,
                factory_crc_checked=rounds in (" F33 X3", " S99 X3"),
                **({"paired_system": True} if rounds == " S99 X3" else {}),
                variant=int(variant, 16) if rounds else None)


def decode(lines):
    lines = [" ".join(line.upper().split()) for line in lines if line.strip()]
    if len(lines) != 4:
        raise ValueError("Expected four lines")
    card = identity(lines[0])
    stop = re.fullmatch(r"STOP GPT (HEADER|ANCHOR|RANGE|EXTENSION|OVERLAP|ARRAY CRC) "
                        r"F([0-3][0-9A-F]{3}) I([0-9]{1,3}) SET ([01]) BACK ([01])", lines[1])
    head = re.fullmatch(f"REV {HEX} SIZE {HEX} MY {HEX} ALT {HEX}", lines[2])
    body = re.fullmatch(f"U {HEX} {HEX} A {HEX} N {HEX} E {HEX}", lines[3])
    if not (stop and head and body) or card["method"] != "PIO":
        raise ValueError("Expected an A05P9/P10/P11/P12 GPT stop after CMD17")
    reason, mask, item, clock, restored = stop.groups()
    flags, index = int(mask, 16), int(item)
    rev, size, my, alt, first, last, start, count, stride = (
        int(s, 16) for s in (*head.groups(), *body.groups()))
    sectors = card["sectors"]
    # We see only the low 32 bits of each LBA. Never infer an exact LBA
    # when the high-word flag is present. A CRC cannot be recomputed from
    # geometry alone. Reserved and extension bytes are also not displayed.
    tests = {0: rev != 65536, 1: not 92 <= size <= 512,
             8: not 50 <= count <= 128, 9: stride not in (128, 256)}
    lba = {3: my != 1, 4: alt != sectors - 1, 5: not 34 <= first <= 8192,
           6: not 21979136 <= last <= sectors - 34, 7: not 2 <= start < 34}
    if flags & (1 << 13):
        # Each LBA with an upper word must also trip its range check.
        # Values already out of range in the low word remain invalid.
        if not flags & 0xf8:
            raise ValueError("Missing LBA error for upper word")
        lba = {bit: fail for bit, fail in lba.items() if fail}
    tests.update(lba)
    tests[10] = not flags & 0x380 and start + (count * stride + 511) // 512 > 34
    if any(bool(flags & (1 << bit)) != fail for bit, fail in tests.items()):
        raise ValueError("Displayed GPT flags conflict with geometry")
    if (bool(flags) != (reason == "HEADER") or (flags & 2 and flags & 0x1800)
            or (size == 92 and flags & 0x1000)):
        raise ValueError("Inconsistent header or CRC state")
    if ((reason in ("HEADER", "ARRAY CRC")) != (index == 0) or index > count or
            (reason == "OVERLAP" and index == 1) or
            (reason == "ANCHOR" and index not in (35, 44, 50)) or
            (reason == "EXTENSION" and stride != 256)):
        raise ValueError("Inconsistent partition index")
    return dict(source="transcript, unverified origin", card=card, stop=reason, entry=index or None,
                conditions=[label for bit, label in enumerate(FAILURES) if flags & (1 << bit)],
                header_crc_reported=None if flags & 2 else not bool(flags & (1 << 11)),
                output_requested=clock == "1", host_restored=restored == "1",
                geometry=dict(revision=rev, header_bytes=size, lba_low_words_only=bool(flags & 8192),
                              my_lba=my, alternate_lba=alt, first_usable=first, last_usable=last,
                              entry_array_lba=start, entry_count=count, entry_size=stride),
                read_metrics=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", type=Path, help="plain text or decoded photo JSON")
    args = parser.parse_args()
    try:
        text = args.panel.read_text(encoding="utf-8-sig")
        lines = json.loads(text)["lines"] if args.panel.suffix == ".json" else text.splitlines()
        if type(lines) is not list or not all(type(line) is str for line in lines):
            raise ValueError("Invalid transcript")
        print(json.dumps(decode(lines), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
