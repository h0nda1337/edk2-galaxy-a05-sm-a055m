"""Decode a complete P17 read-only GPT comparison. No device access."""

import argparse
import json
from pathlib import Path
import re

from inspect_fd import require
from read_emmc_photo import read_lines
from confirm_panel_samples import confirm

N = 122142720
FIELDS = ("current_lba", "alternate_lba", "first_usable", "last_usable", "disk_guid",
          "entry_count", "entry_size", "array_crc_field", "unsupported_count",
          "unsafe_usable_limits", "unsafe_table_position")
SLOTS = ("presence", "type_guid", "unique_guid", "starting_lba", "ending_lba",
         "attributes", "partition_name", "nonzero_unpaired_slot")
CHECKS = {
    "HANDOFF STATE": (0,), "HANDOFF PIO": (0,), "CARD CHANGED": (1,),
    "PRIMARY CHANGED": (2,), "ARRAY CHANGED": (3,), "SAMPLE CHANGED": (4,),
    "TAIL SIGNATURE": (5,), "TAIL HEADER": (5,), "TAIL CRC": (5,), "TAIL UNSAFE": (5,),
    "TAIL ARRAY CRC": (6,), "TABLE CHANGED": (7,), "HEADER CHANGED": (8,),
    "FINAL STATE": (8,), "PLL CHANGED": (8,), "PLL INVALID": (8,), "PLL SOURCE": (8,),
    "HOST RESTORE": (8,), "RESTORE INCOMPLETE": (8,), "PIO TRANSFER": tuple(range(1, 9)),
    "READ ONLY": (8,), "PAD": (8,), "DIFF": (8,),
}


def flags(mask, values):
    return [v for i, v in enumerate(values) if mask & (1 << i)]


def geometry(line, tag):
    m = re.fullmatch(tag + r" Z(512|92) N([0-9]{1,3}) S([0-9]{1,4}) A([0-9]{1,9})"
                     r" F([0-9]{1,9}) L([0-9]{1,9}) U([0-9]{1,3})", line)
    require(m and all(s == str(int(s)) for s in m.groups()), "Malformed geometry")
    z, n, s, a, f, l, u = map(int, m.groups())
    require(u <= min(n, 128), "Invalid number of used entries")
    if tag == "P":
        require(z == 512 and 50 <= n <= 128 and s == 128 and a == 2 and
                34 <= f <= 8192 and 21979136 <= l <= N - 34 and u >= 3, "Unexpected primary")
    return dict(header_bytes=z, slots=n, stride=s, entry_lba=a, first=f, last=l, used=u)


def compare(p, b):
    n, s = b["slots"], b["stride"]
    span = (n+3)//4 if s == 128 and 50 <= n <= 128 else 0
    fields = (False, False, p["first"] != b["first"], p["last"] != b["last"], False,
              n != p["slots"], s != 128, False, not 50 <= n <= 128,
              not (34 <= b["first"] <= 8192 and 21979136 <= b["last"] <= N-34),
              not N-33 <= b["entry_lba"] <= N-1-max(span, 1))
    return sum(1 << i for i, field in enumerate(fields) if field)


def parse(lines):
    require(isinstance(lines, list) and len(lines) == 4 and
            all(isinstance(line, str) and 0 < len(line) <= 58 for line in lines), "Expected four P17 lines")
    top = re.fullmatch(r"A05P17 (OK|PAD|DIFF|STOP) R([0-8]) F([0-7]) BACK([01]) DATA([01])"
                       r" H([0-7][0-9A-F]{2}) E([0-9A-F]{2})", lines[0])
    bottom = re.fullmatch(r"C([01]) X([01]) I([0-9]{1,3}) D([0-9]{1,3}) G([0-9]{1,3})"
                          r" A([0-7]) Q([0-3]) ([A-Z0-9 ]+)", lines[3])
    require(top and bottom, "Missing P17 result or integrity flags")
    v, reason = top[1], bottom[8]
    step, fault, restored, sample = map(int, top.groups()[1:5])
    h, e = int(top[6], 16), int(top[7], 16)
    crc, stable, first, count, changed_range, anchors, invalid = map(int, bottom.groups()[:7])
    require(all(n == str(int(n)) for n in bottom.groups()[:7]), "Noncanonical diagnostic number")
    require(step in CHECKS.get(reason, ()) and bool(fault) == (reason == "PIO TRANSFER"), "Stage mismatch")
    require(sample == int(step >= 5) and crc == int(step >= 7) and
            stable == int(step == 8 and reason not in ("HEADER CHANGED", "PIO TRANSFER")), "Invalid chronology")
    p = geometry(lines[1], "P")
    b = None if lines[2] == "B UNVERIFIED" else geometry(lines[2], "B")
    require(bool(b) == (step >= 6 or reason == "TAIL UNSAFE"), "Incorrect header state")
    if b:
        # Current/alternate and equality of the disk GUID and stored CRC
        # are only signalled by the code. Never infer their actual values.
        require(h & ~0x93 == compare(p, b) and bool(h & 0x743) == (reason == "TAIL UNSAFE"),
                "Header differences inconsistent with geometry")
        if not crc:
            require(not b["used"], "Count before array verification")
            b["used"] = None
    else:
        require(not h, "Reported differences before header verification")
    if crc:
        largest = max(p["slots"], b["slots"])
        require(bool(count) == bool(e) == bool(first) and count + first <= largest+1 and
                (not changed_range or first <= changed_range <= largest) and
                bool(changed_range) == bool(e & 0x19) and anchors.bit_count() <= count and
                all(not (anchors & (1 << i)) or first <= k for i, k in enumerate((35, 44, 50))),
                "Invalid slot comparison")
        require(abs(p["used"] - b["used"]) <= count and
                (p["used"] == b["used"] or e & 1) and
                (not e & 0x80 or h & 0x20) and
                (not h & 0x80 or h & 0x20 or e), "Inconsistent compared arrays")
    else:
        require(not any((e, first, count, changed_range, anchors, invalid)), "Entries decoded without CRC")
    if reason in ("HOST RESTORE", "RESTORE INCOMPLETE"):
        require(not restored, "Restoration state disagrees")
    if reason in ("READ ONLY", "PAD", "DIFF"):
        expected = "OK" if not (h or e or invalid) else "PAD" if h in (0x20, 0xa0) and not (e or invalid) else "DIFF"
        require(restored and stable and v == expected and reason == ("READ ONLY" if v == "OK" else v),
                "Contradictory final verdict")
    else:
        require(v == "STOP", "Unexpected completion")
    return dict(profile="emmc-tail", verdict=v, detail=reason, last_step=step, reader_fault=fault,
                host_fields_restored=bool(restored), primary=p, secondary=b, primary_rechecked=step >= 4,
                sample_64k_verified=bool(sample), secondary_header_crc_ok=bool(b),
                secondary_array_attempted=step >= 6, secondary_array_crc_ok=bool(crc),
                secondary_repeated_identically=bool(stable), header_differences=flags(h, FIELDS),
                entry_differences=flags(e, SLOTS), different_slots=count if crc else None,
                first_difference=first or None, first_range_difference=changed_range or None,
                affected_anchors=flags(anchors, ("boot", "super", "userdata")),
                secondary_defects=flags(invalid, ("range", "overlap")),
                full_handoff=v == "OK", card_write_commands=0, measured_read_metrics=None)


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
