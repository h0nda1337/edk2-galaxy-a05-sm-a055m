"""Decode a four-line P18 read-only rescan. No disk or device access."""

import argparse
import json
from pathlib import Path
import re

from check_emmc_tail import FIELDS, flags
from confirm_panel_samples import confirm
from inspect_fd import require
from read_emmc_photo import read_lines

HYPOTHESES = ("backup_50_slots", "backup_55_slots", "backup_14_sectors",
              "primary_55_pad_00", "primary_55_pad_ff", "primary_raw_32_sectors",
              "all_00", "all_ff")
CHECKS = {
    "HANDOFF STATE": (0,), "HANDOFF PIO": (0,), "CARD CHANGED": (1,),
    "PRIMARY CHANGED": (2, 41), "ARRAY CHANGED": (3, 42), "SAMPLE CHANGED": (4, 43),
    "TAIL SIGNATURE": (5,), "TAIL HEADER": (5,), "TAIL CRC": (5,), "TAIL UNSAFE": (5,),
    "SCAN PROFILE": (5,), "CRC ENGINE": (39,), "HEADER CHANGED": (40,),
    "PIO TRANSFER": tuple(range(1, 44)),
    **dict.fromkeys(("FINAL STATE", "PLL CHANGED", "PLL INVALID", "PLL SOURCE", "HOST RESTORE",
                     "RESTORE INCOMPLETE", "READ VARIES", "STABLE CRC", "GPT DIFF", "READ ONLY"), (43,)),
}


def parse(lines):
    require(isinstance(lines, list) and len(lines) == 4 and
            all(isinstance(line, str) and 0 < len(line) <= 58 for line in lines), "Expected four P18 lines")
    top = re.fullmatch(r"A05P18 (OK|STOP) R([0-9]{1,2}) F([0-7]) BACK([01]) DATA([01]) H([0-7][0-9A-F]{2})",
                       lines[0])
    mid = re.fullmatch(r"C([0-7]) M([0-9]{1,2}) S([0-9]{1,2}) X([01]) P([01]) D([01]) K([01])"
                       r" I([0-9]{1,2}) J([0-9]{1,2})", lines[1])
    bot = re.fullmatch(" ".join(ch + r"([0-9]{1,3})" for ch in "ZVNBTUERAO") + r" Y([0-9A-F]{2})", lines[2])
    require(top and mid and bot, "Incomplete P18 results")
    require(all(str(int(s)) == s for s in (top[2], *mid.groups(), *bot.groups()[:-1])), "Unexpected leading zero")
    passed = top[1] == "OK"
    step, fault, back, sample = map(int, top.groups()[1:5])
    h = int(top[6], 16)
    c, m, s, x, p, d, k, i, j = map(int, mid.groups())
    z, v, n, b, t, u, e, r, a, o = map(int, bot.groups()[:-1])
    y = int(bot[11], 16)
    reason = lines[3]
    require(step in CHECKS.get(reason, ()) and passed == (reason == "READ ONLY") and
            bool(fault) == (reason == "PIO TRANSFER"), "Inconsistent status or step")
    require(not passed or back, "Pass before restoration")
    require(sample == (step >= 5) and x == (step > 40) and p == (step == 43) and k == (step >= 40) and
            d == (step == 43 and reason not in ("PIO TRANSFER", "SAMPLE CHANGED")), "Invalid sequence")
    if step < 6:
        require((not h or reason in ("TAIL UNSAFE", "SCAN PROFILE")) and
                bool(h & 0x743) == (reason == "TAIL UNSAFE"), "Unverified header fields")
    else:
        require(not h & ~0xB0, "Unsafe header used")
    if not k:
        require(not any((c, m, s, i, j, z, v, n, b, t, u, e, r, a, o, y)), "Premature array statistics")
    else:
        require(all((0 < pos <= 33-count if count else pos == 0) for pos, count in ((i, m), (j, s))) and
                (m or (c & 1) == ((c >> 1) & 1)) and (s or (c & 1) == (c >> 2)), "Inconsistent comparisons")
        require(0 <= z + v <= 32 and 32-z + 3*v <= n <= 4*(32-z) and
                ((1 <= b <= t <= 128 and n <= t-b+1) if n else b == t == 0), "Invalid occupancy")
        require(3 <= u <= (55 if h & 32 else 128) and e <= r <= min(n, u) and
                a <= 7 and a.bit_count() <= r and 3-a.bit_count() <= u-r and
                o <= (19 if h & 32 else 1), "Inconsistent anchors or slot counts")
        require(o != 1 or (e == r == u and a == 7), "Bad prefix claim")
        if n:
            require(32 - z <= (t-1)//4 - (b-1)//4 + 1, "Too many occupied sectors")
            # The first/last nonzero group outside an exact copy cannot be
            # one of the used entries in that copy.
            if o:
                start = (o - 1)*4 + 1
                end = start + (55 if h & 32 else 128) - 1
                require(n >= u + int(b < start) + int(t > end) and
                        max(start, b) + u - 1 <= min(end, t), "Invalid primary copy extent")
        if z == 32 or v == 32:
            require(not (o or e or r or a) and bool(c & 1) == bool(y & (64 if z == 32 else 128)),
                    "Inconsistent uniform array")
        if not h & 32:
            require(bool(y & 32) == (not h & 128), "Inconsistent primary checksum")
        if reason == "READ VARIES":
            require(m or s, "No variable sector reported")
        elif reason == "STABLE CRC":
            require(not (m or s or c), "Stable failed checksum not demonstrated")
        elif reason == "GPT DIFF":
            require(not (m or s) and c == 7 and (h or o != 1), "Difference not demonstrated")
        elif passed or reason in ("PLL CHANGED", "PLL INVALID", "PLL SOURCE", "HOST RESTORE"):
            require(not (m or s or h) and c == 7 and o == 1, "Consistency not demonstrated")
    return dict(profile="emmc-rescan", verdict=top[1], last_step=step, reader_fault=fault, detail=reason,
                host_restored=bool(back), reference_before=bool(sample), reference_after=bool(d),
                secondary_header_repeated=bool(x), primary_repeated=bool(p),
                header_differences=flags(h, FIELDS) if step >= 6 or h or reason == "SCAN PROFILE" else None,
                independent_crc_check=bool(k),
                crc_matches=[bool(c & (1 << bit)) for bit in range(3)] if k else None,
                identical_on_three_reads=not (m or s) if k else None,
                multi_changed_sectors=m if k else None, first_multi_sector=i or None,
                single_changed_sectors=s if k else None, first_single_sector=j or None,
                first_image=dict(zero_sectors=z, ff_sectors=v, nonzero_chunks=n,
                                 first_nonzero_chunk=b or None, last_nonzero_chunk=t or None,
                                 used_primary_slots=u, identical_slots=e, identical_ranges=r,
                                 matching_anchors=flags(a, ("boot", "super", "userdata")),
                                 primary_at_sector=o or None, crc_hypotheses=flags(y, HYPOTHESES)) if k else None,
                full_handoff=passed, card_write_commands=0, measured_read_metrics=None)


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
            method = source["grid"].get("method", "cell-centres")
            require(method in ("cell-centres", "font-spread-v1"), "Unknown sampling method")
            reader = confirm
            if method == "font-spread-v1":
                from check_panel_blur import check as reader
            info["optical_check"] = reader(args.photo, source["grid"], lines)
            require(info["optical_check"] == source["optical_check"], "Photograph sample totals changed")
    except (ImportError, OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        cli.error(str(exc))
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
