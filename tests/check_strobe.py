"""Exercise the EDK II sampling selectors using synthetic, diskless responses."""

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import random
import re
import struct
import subprocess
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, TIMEOUT, machine_args, verify_handoff, write_entry)
from check_phone_shell import prepare_shell, talk
from hs200_vectors import replay_cmd21
from inspect_fd import inspect_fd
from package_boot_v4 import NATIVE_PROFILES
from qemu_monitor import monitor
from qemu_signals import SHELL, verify_trace, wait_for_marker
from shell_fixture import HEIGHT, make_console

ROOT = Path(__file__).resolve().parents[1]
ALL = (1 << 32) - 1
UNSUPPORTED, DEVICE, TIMEOUT_ERR, CRC, CORRUPT = (2**63 + n for n in (3, 7, 18, 27, 33))
TOP = 0x12814
APP = rb"fs0:\A05Handoff.efi -strobe"
CMD21 = rb"fs0:\A05Handoff.efi -hs200"
LINK = rb"fs0:\A05Handoff.efi -linksim"
LINK_LINES = [b"A05 SIM DDR HS200 HS400 DDR STEPS 31 PAGE 4096 BACK 1",
              b"A05 SIM PLL DDR 49999993 LOW 37499995 FAST 149999978 STEPS 35 BACK 1",
              b"A05 SIM REJECT SWITCH DATA CLOCK CMD21 STROBE"]


@dataclass(frozen=True)
class Case:
    maps: tuple = (ALL, ALL, ALL)
    top: int = TOP
    source: int = 400_000_000
    fault: int = 0
    at: int = 0
    byte: int = 0

    def pack(self):
        return struct.pack("<8I", *self.maps, self.top, self.source, self.fault, self.at, self.byte)


def cases():
    # Every contiguous sweep, including both edges, three initial delays.
    for start in range(32):
        for stop in range(start + 1, 33):
            mask = 2**stop - 2**start
            for initial in (0, 10, 31):
                yield "span", Case((mask,) * 3, 0xA0010014 | initial << 10)
    for masks in ((0, ALL, ALL), (ALL, 0, ALL), (ALL, ALL, 0), (3, 12, 15),
                  (0xe0000007,) * 3, (0x001fff80, 0x003fff00, 0x000ffe00),
                  (0x0007c07c,) * 3, (0xfffff, 0xffff0, 0xff00f), (0xaaaaaaaa,) * 3):
        yield "edges", Case(masks)
    rng = random.Random(0xA055)
    for _ in range(2048):
        masks = tuple(rng.getrandbits(32) | rng.getrandbits(32) for _ in range(3))
        yield "scattered", Case(masks, 0x10014 | rng.randrange(32) << 10)
    for source in (0, 26_000_000, 291_613_998, 291_614_000, 291_614_001, 312_000_000,
                   399_999_998, 400_000_000, 400_000_001, 416_000_000, 583_227_996,
                   583_228_000, 583_228_002, 624_000_000, 800_000_000, 800_000_001, ALL):
        yield "clocks", Case(source=source)
    for top in (0, ALL, 0x2814, 0x12813):
        yield "electrical", Case(top=top)
    for kind, values in ((15, [0, 1_200_000, 1_800_000, 3_300_000]),
                         (16, [0, 650_000, 699_999, 700_000, 800_000, 800_001])):
        for uv in values:
            yield "electrical", Case(fault=kind, at=uv)
    for width in (0, 1, 4, 8):
        yield "electrical", Case(fault=17, byte=width)
    for value in range(256):
        yield "card_type", Case(fault=7, byte=value)
    for kind, values in ((8, range(6, 10)), (9, range(16)), *((x, [0]) for x in range(10, 15))):
        for value in values:
            yield "card_state", Case(fault=kind, byte=value)
    for kind in (2, 3, 4):
        for at in range(104):
            yield "fatal", Case(fault=kind, at=at)
    for at in range(96, 104):
        yield "margin", Case(fault=1, at=at)
    for byte in range(512):
        yield "truncation", Case(fault=5, at=103, byte=byte)
        yield "bit_flip", Case(fault=6, at=103, byte=byte)


def expected(c):
    """Independent oracle: enumerate all substrings and score possible centers."""
    def fail(status, calls):
        return [status, calls] + [0] * 7

    # The ranges come directly from the offline board audit and QD1 budget.
    div = next((d for d in (2, 4) if 145_807_000 * d <= c.source <= 200_000_000 * d
                and c.source % d == 0), None)
    bad = {7: c.byte & 0x56 != 0x56, 8: c.byte not in (7, 8), 9: c.byte & 15 != 2,
           15: c.at != 1_800_000, 16: not 700_000 <= c.at <= 800_000, 17: c.byte != 8}
    if (not div or c.top & 0x1001f != 0x10014 or bad.get(c.fault, False) or 10 <= c.fault <= 14):
        return fail(UNSUPPORTED, 0)
    if c.fault in (2, 3, 4):
        return fail(TIMEOUT_ERR if c.fault == 2 else DEVICE, c.at + 1)
    if c.fault == 5 or (c.fault == 6 and c.byte != 183):
        return fail(CORRUPT, c.at + 1)
    if c.fault == 1:
        return fail(CRC, c.at + 1)
    mask = ALL
    for i, m in enumerate(c.maps):
        mask &= m
        if not mask:
            return fail(CRC, 32 * (i + 1))
    initial = (c.top >> 10) & 31
    centers = []
    for run in re.finditer("1{5,}", f"{mask:032b}"[::-1]):
        for tap in range(run.start(), run.end()):
            margin = min(tap - run.start(), run.end() - 1 - tap)
            centers.append((len(run[0]), margin, -abs(tap - initial), -tap, run.start()))
    if not centers:
        return fail(CRC, 96)
    width, _, _, negative, first = max(centers)
    tap = -negative
    word = (c.top & ~0x7c00) | tap << 10
    return [0, 104, c.source // div, div, mask, first, width, tap, word,
            tap, tap-2, tap+2, tap-1, tap+1, tap, tap, tap]


def link_model(fd, edk, exe, source, *objects):
    arch = fd.parent.parent / "AARCH64"
    inc = edk / "MdePkg/Include"
    obj = arch / "A05Pkg/Library/A05StrobeLib/A05StrobeLib/OUTPUT"
    libs = [arch / f"MdePkg/Library/{name}/{name}/OUTPUT/{name}.lib"
            for name in ("BaseLib", "BaseMemoryLib", "BaseDebugLibNull")]
    subprocess.run(["aarch64-linux-gnu-gcc", "-static", "-O2", "-std=gnu11", "-fshort-wchar",
                    "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
                    "-I", inc, "-I", inc / "AArch64", "-I", ROOT / "A05Pkg/Include",
                    ROOT / "tests" / source, *(obj / name for name in objects),
                    "-Wl,--gc-sections,--start-group",
                    *libs, "-Wl,--end-group", "-o", exe], check=True)


def replay(fd, edk, exe):
    link_model(fd, edk, exe, "ReplayStrobe.c", "A05StrobeLib.obj")
    tests = list(cases())
    output = subprocess.run(["qemu-aarch64", exe], input=b"".join(c.pack() for _, c in tests),
                            stdout=subprocess.PIPE, check=True, timeout=150)
    totals, accepted = Counter(), 0
    for (group, case), line in zip(tests, output.stdout.splitlines(), strict=True):
        actual, goal = list(map(int, line.split())), expected(case)
        if len(actual) != 17 or actual[:len(goal)] != goal:
            raise ValueError(f"{case}: got {actual}, expected {goal}")
        totals[group] += 1
        accepted += int(goal[0] == 0)
    return dict(groups=totals, cases=len(tests), passed=accepted, rejected=len(tests) - accepted)


def run_shell(fd, model, board, shape, directory, *, extra_checks=()):
    prefix, machine, tree = prepare_shell(directory, board, model, shape)
    stride = make_console(tree, "native")
    entry = directory / "entry.bin"
    for level in (1, 2):
        active = prefix if level == 1 else b""
        write_entry(entry, prefix=active)
        endpoint = directory / f"qmp-{level}"
        trace = endpoint.with_suffix(".log")
        args = machine_args(model, fd, tree, machine, entry, level, len(active),
                            endpoint, trace, (BASE - 4, BASE + stride * HEIGHT), "stdio")
        with subprocess.Popen([*args, "-nodefaults"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            try:
                with monitor(vm, endpoint, time.monotonic() + TIMEOUT) as (command, word):
                    if command("query-block") or b"Galaxy A05  SM-A055M" not in talk(vm, trace):
                        raise ValueError("Expected the diskless Shell")
                    if b"Fv(A9C4BEEF-8670-4B9D-99C9-E0FCA5D26909)" not in talk(vm, trace, b"map -r"):
                        raise ValueError("Expected application in firmware volume")
                    lines = [b"A05 SIM HS400 200000000 DIV 2 MAP 000FFE00 TAP 14 WIDTH 11 DS 00013814",
                             b"A05 SIM REJECT CRC TIMEOUT DATA"]
                    cmd21 = [b"A05 SIM HS200 CMD21 EDGE 1 TAP 44 WIDTH 13 CMD ACF05FEC DAT 80003FB3",
                             b"A05 SIM REJECT BANK TIMEOUT CRC SHORT R1 DATA"]
                    checks = [(app + b" invalid", [], b"0x2") for app in (APP, CMD21, LINK)]
                    checks.extend([(CMD21, cmd21, b"0x0"), (APP, lines, b"0x0"), (LINK, LINK_LINES, b"0x0")] * 2)
                    checks.extend(extra_checks)
                    for option, expected_lines, status in checks:
                        out = talk(vm, trace, option)
                        got = [s for s in out.splitlines() if s.startswith(b"A05 SIM")]
                        code = talk(vm, trace, b"echo %lasterror%")
                        if got != expected_lines or re.findall(rb"^(0x[0-9a-fA-F]+)\r?$", code, re.M) != [status]:
                            raise ValueError(f"Unexpected tuning test {out!r}, status {code!r}")
                    if command("query-block"):
                        raise ValueError("Unexpected disk after test")
                    talk(vm, trace, b"exit 0", b"A05 BDS  Shell returned successfully.")
                    wait_for_marker(vm, trace, SHELL, time.monotonic() + TIMEOUT)
                    command("stop")
                    verify_trace(trace, SHELL)
                    verify_handoff(command, word, endpoint, tree, level, "native")
                    if any(word(a) != CANARY for a in (BASE - 4, BASE + stride * HEIGHT)):
                        raise ValueError("Framebuffer overflow")
                    command("quit")
                if vm.wait(timeout=5):
                    raise ValueError("Emulator exited with an error")
            finally:
                if vm.poll() is None:
                    vm.terminate()
        yield dict(el=level, shape=shape, repetitions=2, disks=0, synthetic_tap=14,
                   cmd21_tap=44, cmd21_edge=1, link_steps=31, link_faults=7,
                   pll_link_steps=35, pll_link_faults=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--edk2", type=Path, required=True)
    parser.add_argument("--a05-emulator", type=Path, required=True)
    args = parser.parse_args()
    fd = args.firmware.resolve(strict=True)
    info = inspect_fd(fd.read_bytes())
    if info.profile != "qemu-shell" or info.profile in NATIVE_PROFILES:
        parser.error("Expected a QEMU-only lab shell from a local build")
    model = args.a05_emulator.resolve(strict=True)
    runs = []
    with tempfile.TemporaryDirectory() as root:
        edk = args.edk2.resolve(strict=True)
        vectors = replay(fd, edk, Path(root) / "replay")
        hs200 = Path(root) / "cmd21"
        link_model(fd, edk, hs200, "ReplayHs200.c", "Hs200.obj", "A05StrobeLib.obj")
        cmd21 = replay_cmd21(hs200)
        for shape in ("mblocks", "ranks", "contiguous"):
            path = Path(root) / shape
            path.mkdir()
            runs.extend(run_shell(fd, model, args.dtb, shape, path))
    print(json.dumps(dict(hardware_test=False, profile=info.profile, fd_sha256=info.sha256,
                          mode=fd.parent.parent.name, vectors=vectors, cmd21=cmd21, shell=runs), indent=2))


if __name__ == "__main__":
    main()
