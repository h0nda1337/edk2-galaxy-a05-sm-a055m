"""Independent oracle and simulated requests for the A05 CMD21 policy."""

from collections import Counter
from dataclasses import dataclass
import hashlib
import random
import re
import struct
import subprocess

ALL = 2**64 - 1
INVALID, UNSUPPORTED, DEVICE, REMOVED, TIMEOUT, CRC, CORRUPT = (
    2**63 + code for code in (2, 3, 7, 12, 18, 27, 33))
PATTERN_SHA256 = "53090f4593a58c98ee2413812d04c96a4374d1428e2c376aea035e1626a43669"


@dataclass(frozen=True)
class Vector:
    maps: tuple = (ALL,) * 6
    source: int = 400_000_000
    command: int = 0x0523A7FF
    control: int = 0xC5AFBFFF
    edge: int = 0
    fault: int = 0
    at: int = 0
    byte: int = 0
    bad: int = 0

    def pack(self):
        return struct.pack("<6Q8I", *self.maps, self.source, self.command, self.control,
                           self.edge, self.fault, self.at, self.byte, self.bad)


def vectors():
    for first in range(64):
        for stop in range(first + 1, 65):
            mask = (2**stop - 2**first,) * 3
            yield "span", Vector(mask + (0, 0, 0), edge=1)
            yield "span", Vector((0, 0, 0) + mask)
    for mask in (0, ALL, 0xFF000000000000FF, 0x3FF << 27, 0x1F000001F, 0xFF0000FF0000):
        for edge in (0, 1):
            yield "tie", Vector((mask,) * 6, edge=edge)
    rng = random.Random(0xA0550021)
    for _ in range(2048):
        maps = tuple(rng.getrandbits(64) | rng.getrandbits(64) for _ in range(6))
        yield "scattered", Vector(maps, command=rng.getrandbits(32),
                                  control=rng.getrandbits(32) & ~0x4000, edge=rng.randrange(2))
    for n in range(1, 11):
        yield "input", Vector(bad=n)
    yield "input", Vector(edge=2)
    yield "input", Vector(control=0x4000)
    for hz in (26_000_000, 291_614_000, 312_000_000, 400_000_001, 416_000_000,
               583_228_000, 624_000_000, 800_000_000):
        yield "clock", Vector(source=hz)
    for kind in (2, 3, 4, 9, 10):
        for at in range(392):
            yield "fatal", Vector(fault=kind, at=at)
    for at in range(384, 392):
        yield "margin", Vector(fault=1, at=at)
    for at in (0, 191, 192, 383, 391):
        for byte in range(128):
            yield "missing_tail", Vector(fault=5, at=at, byte=byte)
            yield "bit_flip", Vector(fault=6, at=at, byte=byte)
            yield "length", Vector(fault=8, at=at, byte=byte)
        for bit in range(32):
            yield "response", Vector(fault=7, at=at, byte=bit)


def oracle(v):
    def fail(reason, calls):
        return [reason, calls] + [0] * 10

    if 1 <= v.bad <= 5:
        return fail(INVALID, 0)
    div = next((d for d in (2, 4) if 145_807_000 * d <= v.source <= 200_000_000 * d
                and v.source % d == 0), None)
    if not div or v.bad or v.edge > 1 or v.control & 0x4000:
        return fail(UNSUPPORTED, 0)
    if v.fault:
        # Fault vectors always use perfect sweeps. CRC misses here are
        # injected exclusively in the eight mandatory margin checks.
        return fail({1: CRC, 2: TIMEOUT, 5: CORRUPT, 6: CORRUPT, 10: REMOVED}.get(v.fault, DEVICE),
                    v.at + 1)
    masks = [a & b & c for a, b, c in (v.maps[:3], v.maps[3:])]
    choices = []
    for edge, mask in enumerate(masks):
        for base in (0, 32):
            bits = f"{mask:064b}"[::-1][base:base+32]
            for run in re.finditer("1{5,}", bits):
                for tap in range(run.start(), run.end()):
                    margin = min(tap-run.start(), run.end()-1-tap)
                    choices.append((len(run[0]), edge == v.edge, -base, margin, -abs(tap-15),
                                    -tap, edge, base + run.start()))
    if not choices:
        return fail(CRC, 384)
    size, _, neg_base, _, _, neg_pos, edge, first = max(choices)
    tap = -neg_base - neg_pos
    # Lower bank uses 1 enable and a five-bit position. Upper bank
    # enables both, saturates the first and takes its own position.
    encoded = 0xFE0 - neg_pos if neg_base else 0x800 - 32 * neg_pos
    cmd = (v.command & 0xFFFFF000) | encoded
    dat = (v.control & 0xFFFFC003) | (encoded << 2)
    checks = [edge * 64 + tap + offset for offset in (0, -2, 2, -1, 1, 0, 0, 0)]
    return [0, 392, v.source // div, div, *masks, first, size, tap, edge, cmd, dat, *checks]


def replay_cmd21(exe):
    tests = list(vectors())
    out = subprocess.run(["qemu-aarch64", exe], input=b"".join(v.pack() for _, v in tests),
                         stdout=subprocess.PIPE, check=True, timeout=180).stdout
    digest = hashlib.sha256(out[:128]).hexdigest()
    if digest != PATTERN_SHA256:
        raise ValueError(f"Bad CMD21 pattern {digest}")
    totals, accepted = Counter(), 0
    for (group, case), line in zip(tests, out[128:].splitlines(), strict=True):
        actual, expected = list(map(int, line.split())), oracle(case)
        if len(actual) != 20 or actual[:len(expected)] != expected:
            raise ValueError(f"{case}: got {actual}, expected {expected}")
        totals[group] += 1
        accepted += int(expected[0] == 0)
    return dict(pattern_sha256=digest, groups=totals, cases=len(tests), passed=accepted,
                rejected=len(tests)-accepted)
