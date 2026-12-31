"""Decode a four-line SM-A055M A05P9/P10/P11/P12/P14/P15 status panel, without opening any disk."""

import argparse
import json
from pathlib import Path
import re

from check_msdc_clock_sources import ROOT, decode_selectors
from read_emmc_photo import read_lines

FAILURES = (
    "revision", "header_size", "reserved", "my_lba", "alternate_lba",
    "first_usable", "last_usable", "entry_array_lba", "entry_count", "entry_size",
    "entry_array_end", "header_crc", "header_extension", "lba_above_32_bits",
)
HEX = r"([0-9A-F]{8})"


def observe_identity(line):
    match = re.fullmatch(r"A05P1[45] ([0-9]{8,10}) H([0-9A-F]{2}) T([0-9A-F]{2}) R([78]) "
                         r"L([0-9A-F]{2}) C([0-9A-F]{8}) P([0-9A-F]{4}) G([0-3]) V([0-7]) (PIO|X3)", line)
    if not match or len(line) > 58:
        raise ValueError("Expected the A05P14/P15 link header")
    sectors, timing, kind, rev, switch, cfg, top, gates, variant, phase = match.groups()
    sectors = int(sectors)
    timing, switch, cfg, top = (int(field, 16) for field in (timing, switch, cfg, top))
    if not 21979136 + 34 <= sectors <= 0xffffffff or timing & 15 > 3:
        raise ValueError("Invalid A05P14/P15 card or parent selector")
    if cfg & 0x25 != 1 or (phase == "PIO" and variant != "0"):
        raise ValueError("Invalid A05P14/P15 controller or phase")
    mode = ("LEGACY", "HS", "HS200", "HS400")[timing & 15]
    card = card_info("DMA" if phase == "X3" else "PIO", mode, sectors, kind, variant,
                     " S99 X3" if phase == "X3" else None)
    # The panel shows parent selectors, not a frequency or rail measurement.
    report = json.loads((ROOT / "docs/results/msdc-clock-map.json").read_bytes())
    # G is a two-bit integer, with the host gate in bit zero.
    selectors = decode_selectors(top, (int(gates) & 1, int(gates) >> 1), report)
    pll = line.startswith("A05P15 ")
    if pll and phase == "X3" and (top, int(gates)) != (0x0101, 0):
        raise ValueError("P15 requires an open MSDCPLL path")
    card.update(profile="emmc-pll" if pll else "emmc-observe", link_observation=dict(
        hs_timing=timing, drive_strength_code=timing >> 4, ext_csd_rev=int(rev),
        generic_cmd6_ms=10 * switch if switch else None, msdc_cfg=cfg, top=top,
        selectors=selectors,
        gate_status=int(gates), actual_hz=None, signal_uv=None))
    return card


def identity(line):
    if line.startswith(("A05P14 ", "A05P15 ")):
        return observe_identity(line)
    header = re.fullmatch(r"A05 EMMC ([0-9]{8,10}) ([0-9]{1,4}\.[0-9]) GIB "
                          r"(LEGACY|HS|HS200|HS400) (PIO|DMA) QD1 T([0-9A-F]{2}) V(0[0-7])((?: [CF]33| S99)? X3)?", line)
    if not header:
        raise ValueError("Expected an A05P9/P10/P11/P12/P14/P15 eMMC header")
    sectors, gib, mode, method, kind, variant, rounds = header.groups()
    sectors = int(sectors)
    tenths = (sectors * 10 + 2**20) >> 21
    if not 21979136 + 34 <= sectors <= 0xffffffff or gib != f"{tenths // 10}.{tenths % 10}":
        raise ValueError("Invalid A05P9/P10/P11/P12/P14/P15 sector count or capacity")
    if (method == "DMA") != bool(rounds) or (method == "PIO" and variant != "00"):
        raise ValueError("Invalid A05P9/P10/P11/P12/P14/P15 phase")
    return card_info(method, mode, sectors, kind, variant, rounds)


def card_info(method, mode, sectors, kind, variant, rounds):
    device = int(kind, 16)
    return dict(method=method, timing=mode, sectors=sectors, bytes=sectors * 512, device_type=kind,
                hs200_advertised=bool(device & 0x30), hs400_advertised=bool(device & 0xc0),
                hs200_1v8_advertised=bool(device & 0x10), hs400_1v8_advertised=bool(device & 0x40),
                payload_compared_bytes=33 * 2**20 if rounds in (" C33 X3", " F33 X3", " S99 X3") else None,
                factory_crc_checked=rounds in (" F33 X3", " S99 X3"),
                **({"paired_system": True} if rounds == " S99 X3" else {}),
                variant=int(variant, 16) if rounds else None)


def observe_stop(card, lines):
    reason = lines[1].removeprefix("STOP ")
    cfg = re.fullmatch(f"CFG {HEX} MODE ([01]) CKPDN ([01]) RST ([01]) CKSTB ([01])", lines[2])
    cmd = re.fullmatch(f"CMD(8|17|18) EVT {HEX} R1 {HEX} SET ([01]) BACK ([01])", lines[3])
    first = card["link_observation"]["msdc_cfg"]
    if (not cfg or int(cfg[1], 16) != first or
            tuple(map(int, cfg.groups()[1:])) != tuple(first >> bit & 1 for bit in (0, 1, 2, 7))):
        raise ValueError("Inconsistent A05P14/P15 host snapshot")
    is_gpt = reason.startswith("GPT ")
    initial = reason in ("PLL SOURCE", "PLL INVALID")
    expected = "8" if initial else "17" if is_gpt else "18"
    if (not cmd or int(cmd[4]) != 1 - (first >> 1 & 1) or cmd[1] != expected or
            ((is_gpt or initial) and card["method"] != "PIO")):
        raise ValueError("Inconsistent A05P14/P15 command or clock transition")
    return dict(source="transcript, unverified origin", card=card, stop=reason,
                command=int(cmd[1]), events=int(cmd[2], 16), r1=int(cmd[3], 16),
                output_requested=cmd[4] == "1", host_restored=cmd[5] == "1", read_metrics=None)


def decode(lines):
    lines = [" ".join(line.upper().split()) for line in lines if line.strip()]
    if len(lines) != 4:
        raise ValueError("Expected four lines")
    card = identity(lines[0])
    if card.get("profile") == "emmc-pll":
        link = card["link_observation"]
        source = (link["top"], link["gate_status"]) == (0x0101, 0)
        if source == (lines[1] == "STOP PLL SOURCE"):
            raise ValueError("P15 PLL stop inconsistent with selectors")
        if lines[1] in ("STOP PLL SOURCE", "STOP PLL INVALID", "STOP PLL CHANGED"):
            return observe_stop(card, lines)
    if (card.get("profile") in ("emmc-observe", "emmc-pll") and
            lines[1] in ("STOP GPT UNSTABLE 2", "STOP GPT UNSTABLE 3", "STOP GPT ALL ZERO",
                         "STOP GPT ALL FF", "STOP GPT SIGNATURE", "STOP CLOCK PATH CHANGED")):
        return observe_stop(card, lines)
    stop = re.fullmatch(r"STOP GPT (HEADER|ANCHOR|RANGE|EXTENSION|OVERLAP|ARRAY CRC) "
                        r"F([0-3][0-9A-F]{3}) I([0-9]{1,3}) SET ([01]) BACK ([01])", lines[1])
    head = re.fullmatch(f"REV {HEX} SIZE {HEX} MY {HEX} ALT {HEX}", lines[2])
    body = re.fullmatch(f"U {HEX} {HEX} A {HEX} N {HEX} E {HEX}", lines[3])
    if not (stop and head and body) or card["method"] != "PIO":
        raise ValueError("Expected an A05P9/P10/P11/P12/P14/P15 GPT stop after CMD17")
    reason, mask, item, clock, restored = stop.groups()
    if "link_observation" in card and int(clock) != 1 - (card["link_observation"]["msdc_cfg"] >> 1 & 1):
        raise ValueError("Inconsistent initial CKPDN and GPT stop")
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
        lines = read_lines(args.panel)
        print(json.dumps(decode(lines), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
