"""Compare TCG cache operations with the A05 verified DMA workload."""

import re

RECORD = re.compile(rb"A05-CACHE ([CI]) ([0-9a-f]+) ([0-9]+) (dsb|split)")
LINE = 64
PAGE = 4096
MIB = 1024 * 1024


def transfers(buffer):
    # Independent of the data model. Each pass checks a fixed page before
    # reading the logical 1 MiB, 128 KiB and 4 KiB rows. A05P10 has one
    # untimed pass followed by the three benchmark passes.
    for _ in range(4):
        yield buffer, PAGE
        for _ in range(16):
            yield buffer, MIB // 2
            yield buffer + MIB // 2, MIB // 2
        for _ in range(128):
            yield buffer, MIB // 8
        for _ in range(256):
            yield buffer, PAGE


def expected_spans(arena):
    buffer = arena + 2 * PAGE
    # The PIO comparison page must not share a cache line with DMA.
    yield b"C", arena, (MIB + 3 * PAGE) // LINE
    for target, size in transfers(buffer):
        yield b"C", arena, 5
        yield b"C", target, 1
        yield b"C", target + size - LINE, 1
        yield b"I", arena, 5
        yield b"I", target, size // LINE
        yield b"I", buffer - 128, 2
        yield b"I", buffer + MIB, 2
    yield b"I", buffer - PAGE, PAGE // LINE
    yield b"I", buffer + MIB, PAGE // LINE


def verify_cache(trace, arena):
    if arena % PAGE or not 0x6a000000 <= arena <= 0x6e000000 - MIB - 4 * PAGE:
        raise ValueError("Invalid descriptor allocation reported by synthetic MSDC0")
    expected = list(expected_spans(arena))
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
        if not spans and (address >= arena + MIB + 4 * PAGE or address + count * LINE <= arena):
            continue
        if address % LINE or m[4] != b"dsb":
            raise ValueError("Unaligned operand or missing DSB SY in the DMA trace")
        spans.append((m[1], address, count))
    if len(spans) != len(expected):
        raise ValueError(f"Expected {len(expected)} cache ranges with barriers, got {len(spans)}")
    for i, (actual, wanted) in enumerate(zip(spans, expected, strict=True)):
        if actual != wanted:
            raise ValueError(f"Cache range {i} differs: got {actual}, wanted {wanted}")
    payload = spans[5:-2:7]
    return {"line_bytes": LINE, "ranges_ending_in_dsb_sy": len(spans),
            "payload_ranges": len(payload), "payload_ivac_lines": sum(span[2] for span in payload),
            "ivac_lines": sum(span[2] for span in spans if span[0] == b"I"),
            "civac_lines": sum(span[2] for span in spans if span[0] == b"C")}
