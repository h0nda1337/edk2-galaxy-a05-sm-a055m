"""Compare TCG cache operations with the A05 verified DMA workload."""

import re

RECORD = re.compile(rb"A05-CACHE ([CI]) ([0-9a-f]+) ([0-9]+) (dsb|split)")
LINE = 64
PAGE = 4096
MIB = 1024 * 1024


def transfers(buffer, system=False, reopen=False, cross=False):
    # Independent of the data model. Each pass checks a fixed page before
    # reading the logical 1 MiB, 128 KiB and 4 KiB rows. A05P10 has one
    # untimed pass followed by the three benchmark passes.
    # P16 hands the buffer to a new PIO owner immediately after check 417.
    for sweep in range(1 if reopen else 4):
        stage = system and sweep != 0
        yield buffer, PAGE
        for n, size in ((32, MIB // 2), (128, MIB // 8), (256, PAGE)):
            for i in range(n):
                slot = i if stage else (i % 2 if size == MIB // 2 else 0)
                yield buffer + slot * size, size
    if cross:
        for _ in range(8):
            yield buffer, PAGE


def expected_spans(arena, system=False, overlap=False, delayed=False, reopen=False, cross=False):
    if cross and not reopen:
        raise ValueError("The backup DMA crosscheck requires the PIO handoff")
    if reopen and (not system or overlap or delayed):
        raise ValueError("Reopen expects a single verified pass without overlap")
    if (overlap or delayed) and not system:
        raise ValueError("Paired staging requires 16 MiB")
    capacity = 16 * MIB if system else MIB
    buffer = arena + 2 * PAGE
    # The PIO comparison page must not share a cache line with DMA.
    yield b"C", arena, (capacity + 3 * PAGE) // LINE
    for index, (target, size) in enumerate(transfers(buffer, system, reopen, cross)):
        # One whole poisoned row must reach memory before each timed set.
        if cross and index >= 417:
            yield b"C", buffer, PAGE // LINE
        elif system and index >= 417 and index % 417 in (1, 33, 161):
            length = MIB if index % 417 == 161 else 16 * MIB
            yield b"C", buffer, length // LINE
        yield b"C", arena, 5
        yield b"C", target, 1
        yield b"C", target + size - LINE, 1
        pair = overlap and index >= 417 and 1 <= index % 417 <= 32
        second = pair and index % 417 % 2 == 0
        # First half was halted before exposing any of its lines.
        # Defer exactly the 8188 interior lines, never its sentinels.
        if second and delayed:
            yield b"I", target - size + 128, size // LINE - 4
        yield b"I", arena, 5
        if pair and not second:
            yield b"I", target, 2
            yield b"I", target + size - 128, 2
        else:
            yield b"I", target, size // LINE
        yield b"I", buffer - 128, 2
        yield b"I", buffer + capacity, 2
        if second and not delayed:
            yield b"I", target - size + 128, size // LINE - 4
    yield b"I", buffer - PAGE, PAGE // LINE
    yield b"I", buffer + capacity, PAGE // LINE


def verify_cache(trace, arena, system=False, overlap=False, delayed=False, reopen=False, cross=False):
    capacity = 16 * MIB if system else MIB
    if arena % PAGE or not 0x6a000000 <= arena <= 0x6e000000 - capacity - 4 * PAGE:
        raise ValueError("Invalid descriptor allocation reported by synthetic MSDC0")
    expected = list(expected_spans(arena, system, overlap, delayed, reopen, cross))
    spans = []
    for line in trace.splitlines():
        if b"A05-CACHE" not in line:
            continue
        m = RECORD.fullmatch(line)
        if not m:
            raise ValueError(f"Broken or non-contiguous cache operation: {line[:100]!r}")
        address, count = int(m[2], 16), int(m[3])
        if count == 0 or address + LINE * count > 2**64:
            raise ValueError("Invalid cache line range")
        # Early DXE also performs maintenance outside the allocation.
        # From the first overlap until the stop marker, check every run.
        if not spans and (address >= arena + capacity + 4 * PAGE or address + count * LINE <= arena):
            continue
        if address % LINE or m[4] != b"dsb":
            raise ValueError("Unaligned operand or missing DSB SY in the DMA trace")
        spans.append((m[1], address, count))
    if len(spans) != len(expected):
        raise ValueError(f"Expected {len(expected)} cache ranges with barriers, got {len(spans)}")
    for i, (actual, wanted) in enumerate(zip(spans, expected, strict=True)):
        if actual != wanted:
            raise ValueError(f"Cache range {i} differs: got {actual}, wanted {wanted}")
    start = arena + 2 * PAGE
    payload = [s for s in spans if s[0] == b"I" and start <= s[1] < start + capacity]
    return {"line_bytes": LINE, "ranges_ending_in_dsb_sy": len(spans),
            "payload_ranges": len(payload), "payload_ivac_lines": sum(span[2] for span in payload),
            "ivac_lines": sum(span[2] for span in spans if span[0] == b"I"),
            "civac_lines": sum(span[2] for span in spans if span[0] == b"C")}
