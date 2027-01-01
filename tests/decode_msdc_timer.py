"""Decode one latched timing fault in a private LABM0002 QEMU trace.

Only an aggregate progress record is returned. Unlike completed I/O, a
stalled read can be shorter than the NTFS request counted at command issue.
"""

import argparse
import json
from pathlib import Path

from summarize_windows_msdc import COW_EVENT, COW_FIELDS, EBS, require

KINDS = ("", "start_query", "sample_query", "before_start", "deadline", "poll_limit")
MAX_POLL = 131072


def decode(words):
    require(
        len(words) == 3 and all(type(n) is int and n >> 24 == 0xD1 + i for i, n in enumerate(words)),
        "Expected exactly three ordered D1/D2/D3 events",
    )
    header, index, delta = words
    tx = bool(header & (1 << 23))
    kind = (header >> 20) & 7
    flags = (header >> 17) & 7
    left = header & 0x1FFFF
    poll, micros = index & 0xFFFFFF, delta & 0xFFFFFF
    require(
        0 < kind < len(KINDS) and 0 <= left <= 65536 and left % (128 if tx else 4) == 0,
        "Invalid progress",
    )
    require((poll == MAX_POLL if kind == 5 else poll < MAX_POLL), "Invalid poll index")
    require((kind in (3, 4) or not micros) and (kind != 4 or micros >= 1000000), "Invalid delta")
    if kind == 1:
        require(not flags and not poll and left and not left % 512, "Invalid start")
    elif kind == 5:
        require(not flags, "Poll limit has no event snapshot")
    else:
        require(not (poll % 64) or (not left and (tx or flags & 4)), "Not a timer sampling point")
        require(not tx or not (flags & 4 and left), "Early completion is not a timeout")
    irq = (0x100 if flags & 1 else 0) | (8 if flags & 2 else 0) | (0x1000 if flags & 4 else 0)
    return dict(
        direction="write" if tx else "read",
        cause=KINDS[kind],
        poll=poll,
        remaining=left,
        observed_events=irq if kind not in (1, 5) else None,
        absolute_delta_us=micros if kind in (3, 4) else None,
        saturated=micros == 0xFFFFFF,
    )


def records(text):
    rows = []
    for line in text.splitlines():
        if "COW event=" in line:
            m = COW_EVENT.search(line)
            require(m is not None and line.count("COW event=") == 1, "Incomplete COW event")
            values = tuple(map(int, m.groups()[1:]))
            require(values[-1] == 0, "Transport rejection")
            rows.append((int(m[1], 16), values))
        require(
            "Virtual card rejected" not in line and "LAB Windows event=" not in line,
            "Mixed or invalid transport",
        )
    require(rows and rows[0][0] == EBS and sum(k == EBS for k, _ in rows) == 1, "Expected one handoff")
    return rows


def extract(text):
    rows = records(text)
    indices = [i for i, (tag, _) in enumerate(rows) if tag >> 24 in (0xD1, 0xD2, 0xD3)]
    require(
        len(indices) == 3 and indices == list(range(indices[0], indices[0] + 3)),
        "No unique timing report",
    )
    i = indices[0]
    detail = decode([tag for tag, _ in rows[i : i + 3]])
    frozen = rows[i][1]
    require(
        i > 0 and i + 3 < len(rows) and all(c == frozen for _, c in rows[i:]),
        "Missing fault or continuing I/O",
    )
    terminal = rows[i + 3 :]
    first = terminal[0][0]
    prefix = [tag for tag, _ in rows[:i]]
    if first == 0x544D5205:
        require(prefix[:2] == [EBS, 0x03000000] and len(terminal) == 1, "Bad synthetic stop")
    else:
        require(prefix[:3] == [EBS, 0x01000000, 0x02000000], "Missing driver initialization")
        if first == 0x03000005:
            require(i == 3 and detail["direction"] == "read" and len(terminal) == 1, "Bad open failure")
        else:
            require(i > 3 and prefix[3] == 0x03000000, "Missing card open")
            opcodes = (
                (0x0A, 0x2A, 0x8A, 0xAA) if detail["direction"] == "write" else (0x08, 0x28, 0x88, 0xA8)
            )
            require(((first >> 16) & 255) in opcodes and (first >> 8) & 0x7F == 4, "Wrong failing SRB")
            require(all(k >> 24 == 4 and (k & 255) == 5 for k, _ in terminal), "Non-terminal fault")
    require(
        all(
            all(a <= b for a, b in zip(before, after))
            for (_, before), (_, after) in zip(rows[1:], rows[2:])
        ),
        "Non-monotonic counters",
    )
    return dict(
        words=[f"{tag:08x}" for tag, _ in rows[i : i + 3]],
        timer=detail,
        at_stop=dict(zip(COW_FIELDS, frozen, strict=True)),
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trace", type=Path)
    try:
        print(json.dumps(extract(cli.parse_args().trace.read_text(errors="replace")), indent=2))
    except (ValueError, OSError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    main()
