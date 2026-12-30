"""Exercise the native, polled read-only MSDC0 image in a private QEMU fixture."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib

from check_phone_framebuffer import (BASE, END, FIXTURES, expected_pixels, machine_args,
                                     make_fixture, verify_handoff, write_entry)
from qemu_monitor import monitor
from qemu_signals import EMMC, REJECT, verify_trace, wait_for_marker
from shell_output import save_png

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from inspect_fd import inspect_fd
from package_boot_tar import read_boot_only
from package_boot_v4 import unpack_candidate

STRIDE = 736 * 4
DEVICE = 0x11230000
PASS = ("ok", "pio", "large", "hs200", "partial")
STOP = {
    "off": "HOST NOT READY", "busy": "HOST NOT READY", "dma": "HOST NOT READY",
    "dat0-low": "HOST NOT READY", "dirty": "HOST NOT READY", "narrow": "HOST NOT READY",
    "cmd-timeout": "TIMEOUT", "cmd-crc": "CRC OR HOST", "no-command": "DEADLINE",
    "r1": "CARD R1", "data-crc": "CRC OR HOST", "data-timeout": "TIMEOUT",
    "stall": "DEADLINE", "short": "DEADLINE", "missing-done": "DEADLINE",
    "late-crc": "CRC OR HOST", "auto-crc": "CRC OR HOST", "missing-auto": "DEADLINE",
    "auto-error": "AUTO R1", "boot-area": "EXT CSD", "4k": "EXT CSD", "cmdq": "EXT CSD",
    "old": "EXT CSD", "small": "EXT CSD", "bad-gpt": "GPT LAYOUT", "bad-crc": "GPT CRC",
    "bad-array": "GPT ENTRIES", "wrong-super": "GPT ENTRIES", "overlap": "GPT CONFLICT",
    "no-geometry": "LP GEOMETRY", "unstable": "UNSTABLE READ",
    "queue-on": "HOST NOT READY", "gated": "HOST NOT READY", "oversized-fifo": "FIFO SIZE",
    "locked": "CARD R1", "zero": "CARD R1", "auto-zero": "AUTO R1",
    "prior-error": "PRIOR ERROR", "stale": "STALE EVENT", "wrong-userdata": "GPT ENTRIES",
    "bad-secondary": "LP GEOMETRY", "geometry-size": "LP GEOMETRY", "geometry-hash": "LP GEOMETRY",
}
DT_ERRORS = ("absent", "sd", "disabled", "moved", "short-reg", "wrong-host", "clock",
             "no-mmc", "no-screen", "uart-overlap", "reserved-host", "wrong-compatible")


def make_table(case):
    """Synthetic GPT only. Never read a host disk or a saved user partition."""
    sectors = 244277248 if case == "large" else 122142720
    table = bytearray(34 * 512)

    def entry(number, name, start, length):
        struct.pack_into("<16s16sQQQ72s", table, 1024 + (number - 1) * 128, b"type",
                         struct.pack("<I", number), start, start + length - 1, 0, name.encode("utf-16le"))

    entry(35, "boot", 1102032, 65536)
    entry(44, "super", 1490944 + int(case == "wrong-super"), 18022400)
    entry(50, "userdata", 21979136 + int(case == "wrong-userdata"), sectors - 21979136 - 34)
    if case == "overlap":
        entry(45, "conflict", 1490944 + 256, 2048)
    struct.pack_into("<8s4I4Q16sQ3I", table, 512, b"EFI PART", 0x10000, 92, 0, 0, 1, sectors - 1,
                     34, sectors - 34, b"synthetic A05", 2, 128, 128, zlib.crc32(table[1024:]))
    struct.pack_into("<I", table, 528, zlib.crc32(table[512:604]))
    if case in ("bad-gpt", "bad-crc", "bad-array"):
        table[{"bad-gpt": 512, "bad-crc": 528, "bad-array": 1100}[case]] ^= 1
    geometry = bytearray(512)
    struct.pack_into("<II32xIII", geometry, 0, 0x616c4467, 52, 65536, 2, 4096)
    if case == "geometry-size":
        geometry[42] = 2
    geometry[8:40] = hashlib.sha256(geometry[:52]).digest()
    if case == "no-geometry":
        geometry[:52] = bytes(52)
    if case == "geometry-hash":
        geometry[9] ^= 1
    table.extend(geometry)
    if case == "bad-secondary":
        geometry[10] ^= 1
    return table + geometry


def fixture_errors(path, case):
    host = "/mmc@11230000"

    def put(*args):
        subprocess.run(["fdtput", *args[:2], path, *args[2:]], check=True)

    if case in ("absent", "sd", "no-screen"):
        flag, *args = {"absent": ("-r", host), "sd": ("-d", host, "non-removable"),
                       "no-screen": ("-d", "/chosen", "atag,videolfb")}[case]
        subprocess.run(["fdtput", flag, path, *args], check=True)
    elif case == "disabled":
        put("-t", "s", host, "status", "disabled")
    elif case == "wrong-compatible":
        put("-t", "s", host, "compatible", "mediatek,mt9999-mmc")
    elif case in ("moved", "short-reg"):
        reg = ["0", "11230000", "0", "10000", "0", "11cd0000", "0", "1000"]
        if case == "moved":
            reg[1] = "11240000"
        else:
            reg.pop()
        put("-t", "x", host, "reg", *reg)
    elif case == "wrong-host":
        put("-t", "x", host, "host-index", "1")
    elif case == "clock":
        put("-t", "x", host, "max-frequency", "0")
    elif case == "no-mmc":
        put("-t", "x", host, "no-mmc")
    elif case == "uart-overlap":
        put("-t", "x", "/serial@11002000", "reg", "0", "11230000", "0", "1000")
    elif case == "reserved-host":
        put("-t", "x", "/reserved-memory/secdbg-kernel-log", "reg", "0", "11230000", "0", "1000")


def decode(data):
    """Decode actual guest pixels and check every guard and unpainted byte."""
    text = (ROOT / "A05Pkg/Drivers/A05Dxe/Screen.c").read_text(encoding="utf-8")
    letters = re.search(r'Letters\[\] = "([^"]+)"', text)[1]
    glyphs = [tuple(map(int, row.split(","))) for row in re.findall(r"\{(\d+(?:,\d+){6})\}", text)]
    font = dict(zip(glyphs, letters, strict=True))
    reference = bytearray(expected_pixels("native"))
    lines = []
    for i in range(4):
        base = 4 + (269 + i * 21) * STRIDE
        for y in range(21):
            start = base + y * STRIDE
            reference[start:start + 720 * 4] = b"\0\0\0\xff" * 720
        line = ""
        for j in range(58):
            glyph = []
            for y in range(7):
                value = 0
                for x in range(5):
                    pixel = base + (3 + y * 2) * STRIDE + (12 + j * 12 + x * 2) * 4
                    if data[pixel] == 255:
                        value |= 16 >> x
                        for offset in (pixel, pixel + STRIDE):
                            reference[offset:offset + 8] = b"\xff" * 8
                glyph.append(value)
            if tuple(glyph) not in font:
                raise ValueError(f"Bad character in row {i}, column {j}")
            line += font[tuple(glyph)]
        lines.append(line.rstrip())
    if data != reference:
        raise ValueError("Unexpected pixel, padding, stage or framebuffer guard")
    return lines


def check_case(case, lines, counters):
    signature, bad, ext, reads, requests, words, config, blocks = counters
    if signature != 0xa0550001 or bad:
        raise ValueError(f"Wrong emulator or unexpected register access: {counters}")
    if case in DT_ERRORS:
        if (ext, reads, requests, words, config, blocks) != (0, 0, 0, 0, 0x300083, 7):
            raise ValueError("MSDC used with invalid DT")
    elif case in STOP:
        if lines[1:] != ["STOP  " + STOP[case], "", ""]:
            raise ValueError(f"{case}: unexpected panel stop: {lines}")
        before_cmd = STOP[case] in ("HOST NOT READY", "PRIOR ERROR", "STALE EVENT")
        if ext != int(not before_cmd) or requests != (2 if case == "unstable" else 0):
            raise ValueError(f"{case}: unexpected card access: {counters}")
        if before_cmd and any((reads, requests, words)):
            raise ValueError("Commands before validating the host")
    else:
        capacity = 244277248 if case == "large" else 122142720
        mode = "HS200" if case == "hs200" else "HS400"
        if lines[0] != f"A05 EMMC {capacity} SECTORS {capacity / 2**21:.1f} GIB {mode} PIO QD1":
            raise ValueError(f"Missing EXT_CSD result: {lines}")
        for text, label in zip(lines[1:], ("SEQ 1M", "SEQ 128K", "RND 4K"), strict=True):
            result = re.fullmatch(label + r" (\d+\.\d) MB/S  P50 (\d+) US  P95 (\d+) US", text)
            if not result or float(result[1]) <= 0 or not 0 < int(result[2]) <= int(result[3]):
                raise ValueError(f"Invalid read metrics: {lines}")
        expected_words = (1 + 1 + 32 + 2 + 8 + 2 * 32768 + 256 * 8) * 128
        if (ext, reads, requests, words) != (1, 405, 401, expected_words):
            raise ValueError(f"Incomplete read plan: {counters}")
        if (config, blocks) != (0x30008b if case == "pio" else 0x300083, 7):
            raise ValueError("Host state not restored")


def run(folder, args, machine, entry, case, level):
    gpt = folder / "gpt.bin"
    gpt.write_bytes(make_table(case))
    env = dict(os.environ, A05_TEST_GPT=str(gpt), A05_TEST_CARD=case)
    tree = folder / "test.dtb"
    make_fixture(args.dtb or machine, tree)
    fixture_errors(tree, case)
    endpoint = folder / f"s-{case}-{level}"
    trace = endpoint.with_suffix(".log")
    command = machine_args(args.a05_emulator, args.firmware, tree, machine, entry, level, 0,
                           endpoint, trace, (BASE - 4, BASE + END - 4, BASE + END))
    with subprocess.Popen(command, env=env) as proc:
        try:
            deadline = time.monotonic() + 30
            with monitor(proc, endpoint, deadline) as (qmp, read_word):
                expected = (REJECT,) if case in DT_ERRORS else EMMC
                wait_for_marker(proc, trace, expected, deadline)
                qmp("stop")
                verify_trace(trace, expected, 0x6e000000)
                verify_handoff(qmp, read_word, endpoint, tree, level, case)
                counters = [read_word(DEVICE + 0xf00 + x * 4) for x in range(8)]
                path = folder / "display.bin"
                qmp("pmemsave", {"val": BASE - 4, "size": END + 8, "filename": str(path)})
                picture = path.read_bytes()
                if case in DT_ERRORS:
                    if picture != expected_pixels("rejected"):
                        raise ValueError("Early rejection changed the framebuffer")
                    lines = []
                else:
                    lines = decode(picture)
                check_case(case, lines, counters)
                if args.capture and case == "ok" and level == 1:
                    qmp("pmemsave", {"val": BASE, "size": 1600 * STRIDE, "filename": str(path)})
                    frame = path.read_bytes()
                    save_png(args.capture, [frame[y:y + 720 * 4] for y in range(0, len(frame), STRIDE)])
                outcome = "read" if case in PASS else ("reject" if case in DT_ERRORS else "stop")
                print(f"EL{level} {case}: {outcome} verified, {counters[4]} window requests", flush=True)
                return {"level": level, "case": case, "result": outcome, "ext_csd": counters[2],
                        "reads": counters[3], "window_requests": counters[4], "bytes": counters[5] * 4}
        finally:
            proc.terminate()
    # The temporary directory owns the trace and all other scratch files.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--a05-emulator", required=True, type=Path)
    parser.add_argument("--case", choices=PASS + tuple(STOP) + DT_ERRORS)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--from-boot-tar", action="store_true", help="extract one boot.img and verify its FD")
    args = parser.parse_args()
    binary = args.firmware.read_bytes()
    if args.from_boot_tar:
        binary = unpack_candidate(read_boot_only(binary), "emmc-read")
    info = inspect_fd(binary)
    if info.profile != "emmc-read":
        parser.error("Expected the emmc-read FD")
    if any(p and p.exists() for p in (args.capture, args.report)):
        parser.error("Use a new report or screenshot path")
    if args.capture and (args.case not in (None, "ok") or args.capture.suffix != ".png"):
        parser.error("Capture needs a nominal run and .png")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        # Execute exactly the bytes inspected above, including in raw FD mode.
        args.firmware = folder / "image.fd"
        args.firmware.write_bytes(binary)
        machine, entry = folder / "base.dtb", folder / "entry.bin"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                        FIXTURES / "a05m-base.dts"], check=True)
        write_entry(entry)
        cases = (args.case,) if args.case else PASS + tuple(STOP) + DT_ERRORS
        rows = [run(folder, args, machine, entry, case, level) for case in cases for level in (1, 2)]
    if args.report:
        with args.report.open("x", encoding="utf-8") as f:
            json.dump({"hardware_test": False, "firmware_sha256": info.sha256,
                       "test": "synthetic MSDC0, no host disk, no speed claims", "cases": rows}, f, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
