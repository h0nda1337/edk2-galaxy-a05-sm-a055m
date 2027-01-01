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

import gpt_fixture as gpt
import observe_fixture as obs
import reopen_fixture as reopen
import tail_fixture as tail
import rescan_fixture as rescan
import crosscheck_fixture as crosscheck
from dma_cache import verify_cache
from check_phone_framebuffer import (BASE, END, FIXTURES, expected_pixels, machine_args,
                                     make_fixture, verify_handoff, write_entry)
from qemu_monitor import monitor
from qemu_signals import EMMC, REJECT, verify_trace, wait_for_marker
from shell_output import save_png

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from a05_gpt_report import decode as decode_gpt
from check_emmc_sample import load_sample, report as sample_report
from system_read_report import system_sample, SNAPSHOT_SHA256 as SYSTEM_SHA256
from compare_emmc_read import compare
from inspect_fd import inspect_fd
from read_emmc_photo import panel_font
from package_boot_tar import read_boot_only
from package_boot_v4 import unpack_candidate

STRIDE = 736 * 4
DEVICE = 0x11230000
PASS = ("ok", "pio", "large", "hs200", "partial")
STOP = {
    "off": "HOST CLOCK OR MODE", "busy": "HOST BUSY", "dma": "HOST DMA BUSY",
    "dat0-low": "HOST DAT0 LOW", "dirty": "HOST FIFO", "narrow": "HOST WIDTH",
    "cmd-timeout": "TIMEOUT", "cmd-crc": "CRC OR HOST", "no-command": "DEADLINE",
    "r1": "CARD R1", "data-crc": "CRC OR HOST", "data-timeout": "TIMEOUT",
    "stall": "DEADLINE", "short": "DEADLINE", "missing-done": "DEADLINE",
    "late-crc": "CRC OR HOST", "auto-crc": "CRC OR HOST", "missing-auto": "DEADLINE",
    "auto-error": "AUTO R1", "boot-area": "EXT CSD AREA", "4k": "EXT CSD SIZE", "cmdq": "EXT CSD MODE",
    "old": "EXT CSD VERSION", "small": "EXT CSD SIZE", "bad-gpt": "GPT LAYOUT", "bad-crc": "GPT CRC",
    "bad-array": "GPT ENTRIES", "wrong-super": "GPT ENTRIES", "overlap": "GPT CONFLICT",
    "no-geometry": "LP GEOMETRY", "unstable": "UNSTABLE READ",
    "queue-on": "HOST QUEUE", "gated": "HOST CLOCK OR MODE", "oversized-fifo": "FIFO SIZE",
    "locked": "CARD R1", "zero": "CARD R1", "auto-zero": "AUTO R1",
    "prior-error": "PRIOR ERROR", "stale": "STALE EVENT", "wrong-userdata": "GPT ENTRIES",
    "bad-secondary": "LP GEOMETRY", "geometry-size": "LP GEOMETRY", "geometry-hash": "LP GEOMETRY",
}
DT_ERRORS = ("absent", "sd", "disabled", "moved", "short-reg", "wrong-host", "clock",
             "no-mmc", "no-screen", "uart-overlap", "reserved-host", "wrong-compatible")
DMA_DT_ERRORS = ("iommus", "iommu-map", "dma-ranges", "dma-coherent", "reserved-pool", "dma-parent")
DMA_STOP = {
    "dma-high": "DMA HOST", "dma-ctrl": "DMA HOST", "dma-setup": "DMA SETUP",
    "dma-address": "DMA ADDRESS", "dma-early": "DMA EARLY", "dma-hang": "DMA DEADLINE",
    "dma-bd": "DMA ERROR", "dma-protect": "DMA ERROR", "dma-timeout": "DMA TIMEOUT",
    "dma-crc": "DMA ERROR", "dma-second": "DMA ERROR", "dma-no-stop": "DMA STOP",
    "dma-late": "DMA LATE", "dma-owner": "DMA OWNER", "dma-left": "DMA GUARD",
    "dma-right": "DMA GUARD", "dma-corrupt": "DMA MISMATCH", "dma-skip": "DMA SHORT",
    "dma-tail": "DMA SHORT", "dma-first": "DMA SHORT", "dma-missing-half": "DMA SHORT",
}


CLOCK_PASS = ("gated", "gated-pio", "settle", "gated-relock")
CLOCK_DT_ERRORS = ("top-base", "infra-size", "infra-name", "top-disabled", "clk-parent", "clk-names",
                   "clk-cells", "clk-ids", "clk-uart", "clk-reserved", "clk-short")
CLOCK_STOP = {
    "off": "HOST CFG INVALID", "floating": "HOST CFG INVALID", "mode": "HOST MODE",
    "reset": "HOST RESET", "voltage": "HOST VOLTAGE SWITCH", "no-lock": "HOST CKSTB LOW",
    "changing": "HOST CONFIG CHANGED", "gated-no-lock": "HOST CKSTB LOW",
    "gated-dma-ctrl": "HOST CLOCK BUSY", "gated-stale": "HOST CLOCK BUSY",
    "gated-ignored": "HOST CKPDN LOW", "gated-bounce": "HOST CLOCK READBACK",
    "gated-lost": "HOST CKSTB LOW", "gated-undo": "HOST RESTORE",
    **{"gated-" + k: STOP[k] for k in ("busy", "dma", "dat0-low", "queue-on", "narrow", "dirty",
                                       "prior-error", "cmd-timeout", "cmd-crc")},
    **{"gated-" + k: DMA_STOP[k] for k in ("dma-crc", "dma-no-stop", "dma-left")},
}
CLOCK_BLOCK = ("gated-ignored", "gated-bounce", "gated-lost")
CLOCK_ATTEMPT = ("gated", "gated-pio", "gated-relock", "gated-undo", "gated-cmd-timeout",
                 "gated-cmd-crc", "gated-dma-crc", "gated-dma-no-stop", "gated-dma-left") + CLOCK_BLOCK
CLOCK_NO_UNDO = ("gated-ignored", "gated-bounce", "gated-dma-no-stop", "gated-dma-left")

RESTORE_STOP = ("restore-addr", "restore-ctrl", "restore-cfg")
SAMPLE_STOP = {"sample-seq": "FACTORY SEQ CRC", "sample-rnd": "FACTORY RND CRC",
               "sample-absent": "FACTORY SEQ CRC", "verify-shadow": "FACTORY RND CRC"}

# Each case identifies the last permitted DMA start. A logical 1 MiB call
# completes both halves before the independent byte comparison.
VERIFY_STOP = {
    "pio-shadow": ("PIO MISMATCH", 0),
    "verify-first": ("DATA 1M", 3), "verify-second": ("DATA 1M", 3),
    "verify-last-1m": ("DATA 1M", 33), "verify-128k": ("DATA 128K", 34),
    "verify-last-128k": ("DATA 128K", 161), "verify-4k": ("DATA 4K", 162),
    "verify-last-4k": ("DATA 4K", 417), "verify-shadow": ("DATA 4K", 417),
    "verify-round1": ("DMA MISMATCH", 418),
}


TIMED_STOP = {
    "unstable": ("TIMED 1M", 450), "timed-1m": ("TIMED 1M", 450),
    "timed-last-1m": ("TIMED 1M", 450), "timed-last-128k": ("TIMED 128K", 578),
    "timed-hole": ("TIMED 128K", 578), "timed-last-4k": ("TIMED 4K", 834),
    "timed-second": ("TIMED 128K", 995), "timed-final": ("TIMED 4K", 1668),
}


# Last permitted DMA start in the first timed pair. The second CMD18
# can fail before its engine starts, or its engine can fail to stop.
PAIR_STOP = {
    "paired-first-short": ("DMA SHORT", 419), "paired-first-tail": ("DMA SHORT", 419),
    "paired-command": ("CRC OR HOST", 419), "paired-second-crc": ("DMA ERROR", 420),
    "paired-second-hole": ("TIMED 1M", 450), "paired-second-tail": ("DMA SHORT", 420),
    "paired-owner": ("DMA OWNER", 420), "paired-late": ("DMA LATE", 420),
    "paired-stuck": ("DMA STOP", 420), "paired-address": ("DMA ADDRESS", 419),
    "paired-left": ("DMA GUARD", 419), "paired-right": ("DMA GUARD", 420),
    "paired-far": ("DMA GUARD", 1668),
}
PAIR_QUARANTINE = {"paired-stuck": 1024, "paired-left": 1024, "paired-right": 1024, "paired-far": 8}


def matrix(profile):
    if profile == "qemu-crosscheck":
        return crosscheck.PASS, crosscheck.STOP | crosscheck.EARLY, DT_ERRORS + DMA_DT_ERRORS + obs.PLL_DT + crosscheck.TAGS
    if profile == "qemu-scsi":
        passed, stopped, rejected = matrix("emmc-rescan")
        return passed, stopped, rejected + ("missing-scsi-tag", "valued-scsi-tag")
    if profile == "emmc-rescan":
        return rescan.PASS, rescan.STOP | rescan.EARLY, DT_ERRORS + DMA_DT_ERRORS + obs.PLL_DT
    if profile == "emmc-tail":
        return tail.PASS, tail.STOP | tail.EARLY, DT_ERRORS + DMA_DT_ERRORS + obs.PLL_DT
    if profile == "emmc-reopen":
        return reopen.PASS, reopen.STOP | reopen.EARLY, DT_ERRORS + DMA_DT_ERRORS + obs.PLL_DT
    if profile == "emmc-pll":
        passed, stopped, rejected = matrix("emmc-observe")
        stopped.update(obs.PLL_STOP)
        return passed + obs.PLL_PASS, stopped, rejected + obs.PLL_DT
    if profile == "emmc-observe":
        passed, stopped, rejected = matrix("emmc-system")
        stopped.update(obs.STOP)
        return passed + obs.PASS, stopped, rejected
    if profile == "qemu-overlap":
        passed, stopped, rejected = matrix("emmc-system")
        stopped.update({key: value[0] for key, value in PAIR_STOP.items()})
        return passed, stopped, rejected
    if profile == "emmc-system":
        passed, stopped, rejected = matrix("emmc-crc")
        stopped.update({key: value[0] for key, value in TIMED_STOP.items()})
        return passed, stopped, rejected
    if profile == "emmc-crc":
        passed, stopped, rejected = matrix("emmc-verify")
        stopped.update(SAMPLE_STOP)
        return passed, stopped, rejected
    passed, stopped, rejected = PASS, STOP.copy(), DT_ERRORS
    if profile in ("emmc-dma", "emmc-clock", "emmc-gpt", "emmc-verify"):
        rejected += DMA_DT_ERRORS
        stopped.update(DMA_STOP)
    if profile in ("emmc-clock", "emmc-gpt", "emmc-verify"):
        passed += CLOCK_PASS
        rejected += CLOCK_DT_ERRORS
        del stopped["gated"]
        stopped.update(CLOCK_STOP)
    if profile in ("emmc-gpt", "emmc-verify"):
        passed += gpt.PASS
        stopped.update(gpt.STOP)
    if profile == "emmc-verify":
        stopped.update({name: result[0] for name, result in VERIFY_STOP.items()})
        stopped.update(dict.fromkeys(RESTORE_STOP, "DMA RESTORE"))
    return passed, stopped, rejected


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

    pll, osc = "/apmixed@1000c000", "/clocks/clk26m"
    if case in reopen.ROOM:
        start, size = {"spare-0": ("4e000000", "1c000000"),
                       "spare-256": ("5e000000", "2000000"),
                       "spare-shift": ("4e000000", "2000000")}[case]
        subprocess.run(["fdtput", "-p", "-t", "x", path, "/reserved-memory/a05-test", "reg",
                        "0", start, "0", size], check=True)
    elif case in ("pll-absent", "osc-absent"):
        subprocess.run(["fdtput", "-r", path, pll if case == "pll-absent" else osc], check=True)
    elif case in ("pll-disabled", "osc-disabled"):
        put("-t", "s", pll if case == "pll-disabled" else osc, "status", "disabled")
    elif case in ("pll-compatible", "osc-compatible"):
        put("-t", "s", pll if case == "pll-compatible" else osc, "compatible", "test,mismatch")
    elif case in ("pll-moved", "pll-size"):
        put("-t", "x", pll, "reg", "0", "1000d000" if case == "pll-moved" else "1000c000",
            "0", "2000" if case == "pll-size" else "1000")
    elif case in ("pll-cells", "osc-cells"):
        put("-t", "x", pll if case == "pll-cells" else osc, "#clock-cells", "2")
    elif case == "pll-handle":
        put("-t", "x", pll, "phandle", "0")
    elif case == "pll-remap":
        put("-t", "x", pll, "iommus", "1")
    elif case == "osc-rate":
        put("-t", "i", osc, "clock-frequency", "24000000")
    elif case in ("absent", "sd", "no-screen"):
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
    elif case in DMA_DT_ERRORS:
        prop = "memory-region" if case == "reserved-pool" else case
        put("-t", "x", "/" if case in ("iommu-map", "dma-ranges") else host, prop, "1")

    elif case in CLOCK_DT_ERRORS:
        top, infra = "/topckgen@10000000", "/infracfg_ao@10001000"
        if case == "top-base":
            put("-t", "x", top, "reg", "0", "11230000", "0", "1000")
        elif case == "infra-size":
            put("-t", "x", infra, "reg", "0", "10001000", "0", "2000")
        elif case == "infra-name":
            put("-t", "s", infra, "compatible", "mediatek,infracfg_ao")
        elif case == "top-disabled":
            put("-t", "s", top, "status", "disabled")
        elif case == "clk-names":
            put("-t", "s", host, "clock-names", "source", "hclk", "source_cg", "other")
        elif case == "clk-cells":
            put("-t", "x", infra, "#clock-cells", "2")
        elif case in ("clk-uart", "clk-reserved"):
            target = "/serial@11002000" if case == "clk-uart" else "/reserved-memory/secdbg-kernel-log"
            put("-t", "x", target, "reg", "0", "10001000", "0", "1000")
        else:
            words = subprocess.check_output(["fdtget", "-tx", path, host, "clocks"], text=True).split()
            if case == "clk-parent":
                words[0] = words[2]
            elif case == "clk-ids":
                words[5] = "4d"
            else:
                words.pop()
            put("-t", "x", host, "clocks", *words)


def decode(data):
    """Decode actual guest pixels and check every guard and unpainted byte."""
    font = panel_font()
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


def check_clock(case, lines, counters, clock, passed, stopped, rejected, gpt9=False, verify=False, pit_table=None):
    initial, writes, on, off, gates, samples = clock
    _, _, ext, reads, requests, words, config, blocks = counters
    observed = pit_table is not None or case in gpt.GATED
    attempted = case in CLOCK_ATTEMPT or observed
    if (on, off) != (int(attempted), int(attempted and case not in CLOCK_NO_UNDO)):
        raise ValueError(f"{case}: wrong CKPDN lifetime: {clock}")
    if observed and initial != 0x02200199:
        raise ValueError("The observed MSDC0 configuration was not injected")
    if case in rejected:
        if any(clock[1:]):
            raise ValueError("MMIO with invalid clock tree")
        return
    if not samples:
        raise ValueError("No CFG sample")
    if case in ("no-lock", "gated-no-lock", "gated-lost", "settle", "gated-relock") and samples < 5:
        raise ValueError("Clock did not get a chance to stabilize")
    if case in passed:
        if gates or not writes or config != (initial | 0x80) or blocks != 7:
            raise ValueError(f"{case}: clock not restored: {clock} {counters}")
        return
    if gpt9 and case in gpt.PANEL:
        table = pit_table if pit_table is not None else gpt.variant(make_table(case), case)
        gpt.check_panel(case, table, lines, counters, clock, observed)
        report = decode_gpt(lines)
        expected_mode = "HS" if observed else "HS400"
        if (report["card"]["timing"] != expected_mode or report["card"]["device_type"] != "57"
                or report["card"]["sectors"] != 122142720 or report["read_metrics"] is not None):
            raise ValueError(f"{case}: invalid card identity on GPT failure: {lines}")
        return
    if case == "gated-undo":
        total = 2053 if verify else 1252 if gpt9 else 418
        if lines[1 if gpt9 else 3] != "STOP  HOST RESTORE" or (ext, reads, requests, blocks) != (1, 4 + total, total, 7):
            raise ValueError(f"Unreported failed restore: {lines} {counters}")
        if gates or config != initial | 2:
            raise ValueError(f"Expected a stuck output: {clock}")
        return
    if lines[1] != "STOP  " + stopped[case]:
        raise ValueError(f"{case}: wrong stop reason: {lines}")
    bits = [(initial >> b) & 1 for b in (0, 1, 2, 7)]
    if lines[2] != f"CFG {initial:08X}  MODE {bits[0]} CKPDN {bits[1]} RST {bits[2]} CKSTB {bits[3]}":
        raise ValueError(f"{case}: bad initial CFG row: {lines}")
    if not ext:
        if (gates, reads, requests, words, blocks) != (7, 0, 0, 0, 7):
            raise ValueError(f"{case}: gate snapshot or pre-command stop failed: {clock} {counters}")
        if case != "stale" and writes != on + off:
            raise ValueError(f"{case}: unexpected host writes before CMD8: {clock}")
        last = {"changing": initial ^ 0x100, "gated-lost": (initial | 2) & ~0x80,
                "stale": initial | 8}.get(case, initial)
        back = int(case in ("gated-bounce", "gated-ignored", "stale"))
        if lines[3] != f"LAST {last:08X} TOP 0602 GATES 01 SET {on} BACK {back}":
            raise ValueError(f"{case}: wrong clock telemetry: {lines} {clock}")
    else:
        status = re.fullmatch(r"CMD(8|17|18) EVT ([0-9A-F]{8}) R1 ([0-9A-F]{8}) SET ([01]) BACK ([01])", lines[3])
        if gates or not status or int(status[4]) != on:
            raise ValueError(f"{case}: wrong command telemetry: {lines}")
        if case in ("gated-cmd-timeout", "gated-cmd-crc", "gated-dma-crc"):
            if int(status[5]) != 1 or config != initial or blocks != 7:
                raise ValueError(f"{case}: wrong state on idle failure: {clock} {counters}")
        if case in ("gated-dma-no-stop", "gated-dma-left") and (status[5] != "0" or config != initial | 2):
            raise ValueError("Configuration write in DMA quarantine")
    if case in CLOCK_BLOCK and config != (initial & ~0x80 if case == "gated-lost" else initial):
        raise ValueError(f"{case}: output not restored: {clock} {counters}")

def check_case(case, lines, counters, dma=None, clock=None, gpt9=False, verify=False, crc=False,
               system=False, overlap=False, pit_table=None, path_mask=None, pll_reads=None):
    observe = path_mask is not None
    pll = pll_reads is not None
    profile = ("emmc-pll" if pll else "emmc-observe" if observe else
               "qemu-overlap" if overlap else "emmc-system" if system else "emmc-crc" if crc else "emmc-verify" if verify else
               "emmc-gpt" if gpt9 else
               "emmc-clock" if clock is not None else
               "emmc-dma" if dma is not None else "emmc-read")
    passed, stopped, rejected = matrix(profile)
    checked = "" if observe else " S99" if system else " F33" if crc else " C33" if verify else ""
    pio = 385 if verify else 1
    if case not in (*passed, *stopped, *rejected):
        raise ValueError("Unexpected case for selected profile")
    if observe:
        complete = case in passed or case == "gated-undo" or case in RESTORE_STOP
        counters = obs.check(case, lines, counters, dma, clock, path_mask, complete, pit_table is not None, decode_gpt, pll_reads)
    if clock is not None:
        check_clock(case, lines, counters, clock, passed, stopped, rejected, gpt9, verify, pit_table)
    base = case.removeprefix("gated-") if clock is not None else case
    signature, bad, ext, reads, requests, words, config, blocks = counters
    if signature != 0xa0550001 or bad:
        raise ValueError(f"Wrong emulator or unexpected register access: {counters}")
    if dma is not None:
        starts, stops, ctrl, cfg, addr, active = dma
        if case in passed or case == "gated-undo" or case in RESTORE_STOP or (observe and case in obs.AFTER + obs.PLL_AFTER):
            expected_starts = 1668 if verify else 1251 if gpt9 else 417
        elif overlap and case in PAIR_STOP:
            expected_starts = PAIR_STOP[case][1]
        elif system and case in TIMED_STOP:
            expected_starts = TIMED_STOP[case][1]
        elif crc and case in SAMPLE_STOP:
            expected_starts = 0
        elif case in VERIFY_STOP:
            expected_starts = VERIFY_STOP[case][1]
        elif case in ("round2", "round3"):
            expected_starts = (418 if case == "round2" else 835) + (417 if verify else 0)
        elif case in ("dma-second", "unstable", "dma-missing-half"):
            # Reference and both halves of the first logical 1 MiB read.
            expected_starts = 420 if verify and case == "unstable" else 3
        elif case in ("dma-first", "dma-tail"):
            expected_starts = 2
        elif base in DMA_STOP and base not in ("dma-high", "dma-ctrl", "dma-setup", "dma-address", "dma-early"):
            expected_starts = 1
        else:
            expected_starts = 0
        if (starts, stops, active) != (expected_starts, expected_starts, int(base in ("dma-no-stop", "paired-stuck"))):
            raise ValueError(f"{case}: wrong DMA lifetime: {dma} {counters} {lines}")
        if case in RESTORE_STOP:
            expected = (0x6100 if case == "restore-ctrl" else 0x3400,
                        0x2002 if case == "restore-cfg" else 0x2000,
                        addr if case == "restore-addr" else 0x51234560)
            if (ctrl, cfg, addr) != expected or (case == "restore-addr" and
                   (not 0x6a000000 <= addr < 0x6e000000 or addr % 4096)):
                raise ValueError(f"{case}: wrong state after blocked restoration: {dma}")
        elif case in PAIR_QUARANTINE:
            if (ctrl, cfg) != (0x6100, 0x2002) or not 0x6a000000 <= addr < 0x6e000000 or addr % 4096:
                raise ValueError(f"{case}: invalid quarantine: {dma}")
        elif base not in ("dma-early", "dma-no-stop", "dma-left", "dma-right"):
            if (ctrl, cfg, addr) != (0x3400, 0x2000, 0x51234560):
                raise ValueError(f"{case}: DMA settings not restored: {dma} {lines}")
    if case in rejected:
        if (ext, reads, requests, words, config, blocks) != (0, 0, 0, 0, 0x300083, 7):
            raise ValueError("MSDC used with invalid DT")
    elif base in DMA_STOP and case != "gated-dma-ctrl":
        if not dma or (clock is None and lines[1:] != ["STOP  " + DMA_STOP[base], "", ""]):
            raise ValueError(f"{case}: unexpected DMA result: {lines}")
        if ext != 1 or requests != pio + starts + int(case == "dma-early") or reads != 4 + requests:
            raise ValueError(f"{case}: unexpected read after DMA failure: {counters}")
    elif case in RESTORE_STOP:
        if ((ext, reads, requests, config, blocks) != (1, 2057, 2053, clock[0], 8)
                or not lines[3].endswith("BACK 0") or not lines[0].endswith(checked + " X3")):
            raise ValueError(f"{case}: improper release of the DMA allocation: {lines} {counters}")
    elif crc and case in SAMPLE_STOP:
        if ((ext, reads, requests, config, blocks) != (1, 389, 385, clock[0], 7)
                or not lines[3].endswith("BACK 1") or " X3" in lines[0]
                or words * 4 != 36 * 512 + 4096 + 17 * 2**20):
            raise ValueError(f"{case}: factory check did not stop before DMA: {lines} {counters}")
    elif overlap and case in PAIR_STOP:
        requested = 385 + starts + int(case == "paired-command")
        stuck = case in PAIR_QUARANTINE
        if ((ext, reads, requests) != (1, 4 + requested, requested)
                or (config, blocks) != (clock[0], PAIR_QUARANTINE.get(case, 7))
                or not lines[0].endswith(checked + " X3") or not lines[3].endswith(f"BACK {int(not stuck)}")
                or any("MB/S" in line for line in lines)):
            raise ValueError(f"{case}: wrong stop after partial pair: {lines} {counters} {dma}")
    elif system and case in TIMED_STOP:
        if ((ext, reads, requests, config, blocks) != (1, 389 + starts, 385 + starts, clock[0], 7)
                or not lines[0].endswith(checked + " X3") or not lines[3].endswith("BACK 1")
                or any("MB/S" in line for line in lines)):
            raise ValueError(f"{case}: timed verification did not discard the complete run")
    elif gpt9 and case in ("round2", "round3", *VERIFY_STOP):
        if (ext, reads, requests) != (1, starts + pio + 4, starts + pio) or clock[0] != config or blocks != 7:
            raise ValueError(f"{case}: missing stop at changed reference")
        if case in VERIFY_STOP and not case.endswith("round1") and " X3" in lines[0]:
            raise ValueError(f"{case}: reported complete qualification on mismatch")
    elif observe and (case in obs.STOP or case in obs.PLL_STOP):
        return  # Exact counters and failure rows were verified by obs.check.
    elif case in stopped and (case != "gated-undo" or gpt9):
        if case == "gated-undo":
            return
        if clock is None and lines[1:] != ["STOP  " + stopped[case], "", ""]:
            raise ValueError(f"{case}: unexpected panel stop: {lines}")
        before_cmd = stopped[case].startswith("HOST ") or stopped[case] in ("PRIOR ERROR", "STALE EVENT")
        expected_requests = (805 if verify else 4 if dma is not None else 2) if case == "unstable" else 0
        if ext != int(not before_cmd) or requests != expected_requests:
            raise ValueError(f"{case}: unexpected card access: {counters}")
        if before_cmd and any((reads, requests, words)):
            raise ValueError("Commands before validating the host")
    else:
        capacity = 244277248 if case == "large" else 122142720
        mode = "HS" if pit_table is not None else "HS200" if case == "hs200" else "HS400"
        method = "DMA" if dma is not None else "PIO"
        header = f"A05 EMMC {capacity} SECTORS {capacity / 2**21:.1f} GIB {mode} {method} QD1"
        if gpt9:
            mode = "HS" if case in gpt.GATED else mode
            header = (f"A05 EMMC {capacity} {capacity / 2**21:.1f} GIB {mode} DMA QD1 "
                      f"T57 V{gpt.VARIANT.get(case, 0):02X}{checked} X3")
        if observe:
            header = obs.header(case, clock[0], True, pit_table is not None, pll)
        if lines[0] != header:
            raise ValueError(f"Missing EXT_CSD result: {lines}")
        for text, label in zip(lines[1:], ("SEQ 1M", "SEQ 128K", "RND 4K"), strict=True):
            if case == "gated-undo" and label == "RND 4K":
                continue
            form = (r" (\d+\.\d{3}) MB/S P50 (\d+) P95 (\d+) NS" if gpt9 else
                    r" (\d+\.\d) MB/S  P50 (\d+) US  P95 (\d+) US")
            if pll and label == "SEQ 1M":
                form += r" K020F6276"
            if pll and label == "SEQ 128K":
                size = {"header96": 96, "header512": 512}.get(case, 92)
                form += f" D{3 if case == 'pll-split' else 2} Z{size}"
            if observe and label == "RND 4K":
                form += r" F[0-9A-F]{8}"
            result = re.fullmatch(label + form, text)
            if not result or float(result[1]) <= 0 or not 0 < int(result[2]) <= int(result[3]):
                raise ValueError(f"Invalid read metrics: {lines}")
        expected_words = (1 + 1 + 32 + 2 + 8 + 2 * 32768 + 256 * 8) * 128
        extra = 17 if dma is not None else 0
        if dma is not None:
            expected_words += 4096 // 4
        if gpt9:
            # Exercise the public transcript reader on the actual guest
            # framebuffer. Never publish virtual speed or count it as a pass
            # against hardware performance targets.
            report = compare(lines)
            if observe and not report["counter_hz"]:
                raise ValueError("Missing P14/P15 counter frequency")
            if (report["rounds"] != 3 or report["factory_crc_checked"] != crc or
                    report.get("timed_bytes_compared") != (99 * 2**20 if system else None) or
                    report["payload_compared_bytes"] != (33 * 2**20 if verify else None)):
                raise ValueError(f"{case}: missing rounds in the panel")
            extra += 834
            expected_words += 2 * (4096 + 33 * 2**20) // 4
        if pit_table is not None:
            count, stride = gpt.HEADER.unpack_from(pit_table, 512)[-3:-1]
            expected_words -= (32 - (count * stride + 511) // 512) * 128
        elif gpt9:
            expected_words -= {"compact": 19, "shifted": 7}.get(case, 0) * 128
        if verify:
            # 384 PIO reference chunks, a 4 KiB DMA comparison and 416
            # transfers for the untimed replay of all 400 logical requests.
            extra += 384 + 417
            expected_words += ((17 + 33) * 2**20 + 4096) // 4
        if (ext, reads, requests, words) != (1, 405 + extra, 401 + extra, expected_words):
            raise ValueError(f"Incomplete read plan: {counters}")
        if clock is None and (config, blocks) != (0x30008b if case == "pio" else 0x300083, 7):
            raise ValueError("Host state not restored")


def verify_clock_mappings(read_word, level, registers, pll=False):
    """Walk the guest's 4 KiB AArch64 stage-1 tables from its first CFG read."""
    el, sctlr, tcr, ttbr_lo, ttbr_hi, mair_lo, mair_hi = registers
    bits = 64 - (tcr & 63)
    if el != level or not sctlr & 1 or tcr & 0xc000 or not 32 <= bits <= 48:
        raise ValueError(f"Unexpected translation regime: {registers}")
    depth = (bits - 12 + 8) // 9
    address_mask = 0x0000fffffffff000
    root = (ttbr_lo | (ttbr_hi << 32)) & address_mask
    mair = mair_lo | (mair_hi << 32)
    entries = {}

    def page(va):
        table = root
        for step in range(depth - 1, -1, -1):
            if not 0x6a000000 <= table < 0x6e000000:
                raise ValueError(f"Table outside SEC pool: {table:#x}")
            address = table + ((va >> (12 + 9 * step)) & 511) * 8
            if address not in entries:
                entries[address] = read_word(address) | read_word(address + 4) << 32
            desc = entries[address]
            if not desc & 1:
                return 0
            if desc & 3 != 3:
                raise ValueError("Expected a page, got a block mapping")
            table = desc & address_mask
        return desc

    extra = (0x1000c000,) if pll else ()
    for va in (0x10000000, 0x10001000, DEVICE, *extra):
        desc = page(va)
        attr = (mair >> (8 * ((desc >> 2) & 7))) & 255
        xn = (1 << 54) | ((1 << 53) if el == 1 else 0)
        if (desc & address_mask != va or (desc & xn) != xn or attr not in (0, 4, 8, 12) or
                not desc & (1 << 10) or (desc >> 6) & 3 != (0 if va == DEVICE else 2)):
            raise ValueError(f"Wrong MMIO mapping for {va:#x}: {desc:#x} attr {attr:#x}")
    holes = () if pll else (0x1000c000,)
    for va in (0x0ffff000, 0x10002000, 0x1000b000, 0x1000d000, DEVICE - 4096,
               DEVICE + 4096, 0x11240000, 0x11cd0000, *holes):
        if page(va):
            raise ValueError(f"Overbroad clock or storage mapping at {va:#x}")


def run(folder, args, machine, entry, case, level, *, pit_replay=None):
    path_gpt = folder / "gpt.bin"
    if pit_replay is None:
        table = make_table(case)
        if args.gpt9:
            table = gpt.variant(table, case)
        expected_case = case
    else:
        table, expected_case = pit_replay
    handoff = getattr(args, "reopen", False)
    audit = getattr(args, "tail", False)
    scan = getattr(args, "rescan", False)
    scsi = getattr(args, "scsi", False)
    cross = getattr(args, "crosscheck", False)
    handoff_model = crosscheck if cross else rescan if scan else tail if audit else reopen
    if handoff:
        table = handoff_model.medium(table, case)
    path_gpt.write_bytes(table)
    env = dict(os.environ, A05_TEST_GPT=str(path_gpt), A05_TEST_CARD=case)
    env.pop("A05_TEST_CROSSCHECK", None)
    if cross:
        env["A05_TEST_CROSSCHECK"] = "1"
        if case in crosscheck.TAGS:
            env["A05_TEST_CARD"] = "ok"
    env.pop("A05_TEST_RESCAN", None)
    if scan:
        env["A05_TEST_RESCAN"] = "1"
    if scsi and case in ("missing-scsi-tag", "valued-scsi-tag"):
        env["A05_TEST_CARD"] = "ok"
    env.pop("A05_TEST_TAIL", None)
    if audit:
        env["A05_TEST_TAIL"] = "1"
    env.pop("A05_TEST_REOPEN", None)
    if handoff:
        env["A05_TEST_REOPEN"] = "1"
    observe = getattr(args, "observe", False)
    pll = getattr(args, "pll", False)
    env.pop("A05_TEST_PLL", None)
    if pll:
        env["A05_TEST_PLL"] = "1"
    env.pop("A05_TEST_OBSERVE", None)
    if observe:
        env["A05_TEST_OBSERVE"] = "1"
    env.pop("A05_TEST_PIT_LAYOUT", None)
    if pit_replay is not None:
        env["A05_TEST_PIT_LAYOUT"] = "1"
    env.pop("A05_TEST_CLOCK", None)
    if args.clock:
        env["A05_TEST_CLOCK"] = "1"
    env.pop("A05_TEST_DMA", None)
    if args.dma:
        env["A05_TEST_DMA"] = "1"
    env.pop("A05_TEST_GPT9", None)
    if args.gpt9:
        env["A05_TEST_GPT9"] = "1"
    env.pop("A05_TEST_VERIFY", None)
    if args.verify:
        env["A05_TEST_VERIFY"] = "1"
    env.pop("A05_TEST_SYSTEM", None)
    if args.system:
        env["A05_TEST_SYSTEM"] = "1"
    env.pop("A05_TEST_PAIR_DELAY", None)
    if args.pair_delay:
        env["A05_TEST_PAIR_DELAY"] = str(args.pair_delay)
    env.pop("A05_TEST_SAMPLE", None)
    if args.crc and case != "sample-absent":
        env["A05_TEST_SAMPLE"] = str(folder / "sample.bin")
    tree = folder / "test.dtb"
    make_fixture(args.dtb or machine, tree)
    if cross and case != "missing-cross-tag":
        value = ["1"] if case == "valued-cross-tag" else []
        subprocess.run(["fdtput", "-t", "x", tree, "/", "a05,qemu-crosscheck-test", *value], check=True)
    if scsi and case != "missing-scsi-tag":
        value = ["1"] if case == "valued-scsi-tag" else []
        subprocess.run(["fdtput", "-t", "x", tree, "/", "a05,qemu-scsi-test", *value], check=True)
    fixture_errors(tree, case)
    endpoint = folder / f"s-{case}-{level}"
    trace = endpoint.with_suffix(".log")
    command = machine_args(args.a05_emulator, args.firmware, tree, machine, entry, level, 0,
                           endpoint, trace, (BASE - 4, BASE + END - 4, BASE + END))
    override = getattr(args, "guest_counter_hz", None)
    if override is not None:
        command[command.index("-cpu") + 1] += f",cntfrq={override}"
    if args.icount:
        command.extend(["-icount", "shift=0,sleep=off"])
    if args.cache_plugin:
        command[command.index("-d") + 1] += ",plugin"
        command.extend(["-plugin", str(args.cache_plugin.resolve(strict=True))])
    with subprocess.Popen(command, env=env) as proc:
        try:
            deadline = time.monotonic() + 30
            with monitor(proc, endpoint, deadline) as (qmp, read_word):
                expected = (REJECT,) if case in args.rejected else EMMC
                wait_for_marker(proc, trace, expected, deadline)
                qmp("stop")
                verify_trace(trace, expected, 0x6e000000)
                verify_handoff(qmp, read_word, endpoint, tree, level, case)
                counters = [read_word(DEVICE + 0xf00 + x * 4) for x in range(8)]
                path = folder / "display.bin"
                qmp("pmemsave", {"val": BASE - 4, "size": END + 8, "filename": str(path)})
                picture = path.read_bytes()
                if case in args.rejected:
                    if picture != expected_pixels("rejected"):
                        raise ValueError("Early rejection changed the framebuffer")
                    lines = []
                else:
                    lines = decode(picture)
                dma = [read_word(DEVICE + 0xf20 + x * 4) for x in range(6)] if args.dma else None
                clock = [read_word(DEVICE + 0xf38 + x * 4) for x in range(6)] if args.clock else None
                path_mask = read_word(DEVICE + 0xf88) if observe else None
                pll_reads = read_word(DEVICE + 0xf8c) if pll else None
                if handoff:
                    side = [read_word(DEVICE + 0xf90 + 4*i) for i in range(3)]
                    extra = {"dense": True} if audit and pit_replay is not None else {}
                    if scan:
                        extra.update(disk=table, scsi=scsi)
                    handoff_model.check(case, level, lines, counters, dma, clock, side, path_mask, pll_reads,
                                        case in args.rejected, **extra)
                else:
                    check_case(expected_case, lines, counters, dma, clock, args.gpt9, args.verify, args.crc, args.system,
                               args.overlap, table if pit_replay is not None else None, path_mask, pll_reads)
                if args.clock and case not in args.rejected:
                    registers = [read_word(DEVICE + 0xf50 + x * 4) for x in range(7)]
                    verify_clock_mappings(read_word, level, registers, pll)
                if args.capture and case == "ok" and level == 1:
                    qmp("pmemsave", {"val": BASE, "size": 1600 * STRIDE, "filename": str(path)})
                    frame = path.read_bytes()
                    save_png(args.capture, [frame[y:y + 720 * 4] for y in range(0, len(frame), STRIDE)])
                outcome = "read" if case in args.passed else ("reject" if case in args.rejected else "stop")
                print(f"EL{level} {case}: {outcome} verified, {counters[4]} window requests", flush=True)
                work = {"clock_path_mask": path_mask} if observe else {}
                if pll:
                    work["pll_reads"] = pll_reads
                    if outcome == "read":
                        work["header_bytes"] = struct.unpack_from("<I", table, 512 + 12)[0]
                if handoff:
                    work.update(panel=lines, reader_commands=side[0], tuning_reads=side[1], handed=side[2])
                    if audit:
                        work.update(model_magic=counters[0], bad_mmio=counters[1], dma_state=dma[2:])
                    if override is not None:
                        work["requested_counter_hz"] = override
                elif observe and outcome == "read":
                    work["guest_counter_hz"] = int(lines[-1].rsplit(" F", 1)[1], 16)
                    if override is not None and work["guest_counter_hz"] != override:
                        raise ValueError("Reported and injected guest counter rates differ")
                if pit_replay is not None and outcome == "stop":
                    work["panel"] = lines
                if args.cache_plugin:
                    work["cache_trace"] = verify_cache(trace.read_bytes(), read_word(DEVICE + 0xf6c), args.system,
                                                     args.overlap, bool(args.pair_delay), handoff, cross)
                if args.pair_delay:
                    delay, pairs, polls, pending, low, high = [read_word(DEVICE + 0xf70 + 4*i) for i in range(6)]
                    if ((delay, pairs, pending) != (args.pair_delay, 48, 0) or polls < 96 or not 0 < low <= high):
                        raise ValueError(f"Missing virtual completion intervals: {delay, pairs, polls, pending, low, high}")
                    work["completion_model"] = dict(interval=delay, pairs=pairs, polls=polls,
                                                    second_poll_min=low, second_poll_max=high)
                if args.icount:
                    # At shift=0 one virtual ns corresponds to one TCG guest
                    # instruction. The counter resolution still limits precision.
                    # No MB/s or latency is exported from an emulated device.
                    counts = []
                    for size, row in zip((1048576, 131072, 4096), lines[1:], strict=True):
                        timings = re.search(r"P50 ([0-9]+) P95 ([0-9]+) NS(?: [FK][0-9A-F]{8}| D[0-7] Z[0-9]+)?$", row)
                        counts.append({"size": size, "p50": int(timings[1]), "p95": int(timings[2])})
                    work["estimated_guest_instructions"] = counts
                return {"level": level, "case": case, "result": outcome, "ext_csd": counters[2],
                        "reads": counters[3], "window_requests": counters[4], "bytes": counters[5] * 4,
                        **work,
                        **({"clock": clock, "config_after": counters[6], "blocks_after": counters[7]} if clock else {}),
                        "dma_starts": dma[0] if dma else 0, "dma_stops": dma[1] if dma else 0}
        finally:
            proc.terminate()
    # The temporary directory owns the trace and all other scratch files.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--a05-emulator", required=True, type=Path)
    all_cases = tuple(dict.fromkeys(PASS + tuple(STOP) + DT_ERRORS + DMA_DT_ERRORS + tuple(DMA_STOP) +
                                    CLOCK_PASS + tuple(CLOCK_STOP) + CLOCK_DT_ERRORS + gpt.PASS + tuple(gpt.STOP) +
                                    tuple(VERIFY_STOP) + RESTORE_STOP + tuple(SAMPLE_STOP) + tuple(TIMED_STOP) +
                                    tuple(PAIR_STOP) + obs.PASS + tuple(obs.STOP) + reopen.PASS +
                                    tuple(reopen.STOP) + tuple(reopen.EARLY) + tail.PASS + tuple(tail.STOP) +
                                    rescan.PASS + tuple(rescan.STOP) + obs.PLL_DT +
                                    tuple(crosscheck.DIFF) + tuple(crosscheck.READ_FAULTS) + crosscheck.TAGS +
                                    ("missing-scsi-tag", "valued-scsi-tag")))
    parser.add_argument("--case", choices=all_cases)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--super-image", type=Path, help="A055MUBUGDZB2 sparse super (ZIP also allowed for emmc-crc)")
    parser.add_argument("--guest-counter-hz", type=int,
                        help="Set the virtual ARM timer frequency for a P14 nominal replay")
    parser.add_argument("--icount", action="store_true",
                        help="Estimate guest instructions for --case ok, not I/O or wall time")
    parser.add_argument("--pair-delay", type=int, default=0,
                        help="Delay second-half completion by virtual ticks under TCG icount")
    parser.add_argument("--cache-plugin", type=Path,
                        help="Check executed AArch64 cache ranges with a05-ivac.so on profiles 10 through 18, qemu-scsi and qemu-crosscheck")
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--tail-pit", type=Path, help="P17, P18, qemu-scsi and qemu-crosscheck, additional dense-layout matrix from the factory PIT")
    parser.add_argument("--from-boot-tar", action="store_true", help="extract one boot.img and verify its FD")
    profiles = ("emmc-read", "emmc-dma", "emmc-clock", "emmc-gpt", "emmc-verify", "emmc-crc", "emmc-system",
                "qemu-overlap", "emmc-observe", "emmc-pll", "emmc-reopen", "emmc-tail", "emmc-rescan", "qemu-scsi", "qemu-crosscheck")
    parser.add_argument("--profile", choices=profiles,
                        help="verify a specific profile, default emmc-read for TAR input")
    args = parser.parse_args()
    binary = args.firmware.read_bytes()
    origin = {"format": "boot-tar" if args.from_boot_tar else "fd",
              "input_sha256": hashlib.sha256(binary).hexdigest(),
              "fixture_sha256": hashlib.sha256((FIXTURES / "a05-msdc.inc").read_bytes()).hexdigest()}
    if args.from_boot_tar:
        binary = unpack_candidate(read_boot_only(binary), args.profile or "emmc-read")
    info = inspect_fd(binary)
    if args.profile and info.profile != args.profile:
        parser.error("The firmware does not match --profile")
    if info.profile not in profiles:
        parser.error("Expected an eMMC diagnostic")
    args.overlap = info.profile == "qemu-overlap"
    args.scsi = info.profile == "qemu-scsi"
    args.crosscheck = info.profile == "qemu-crosscheck"
    args.rescan = info.profile == "emmc-rescan" or args.scsi or args.crosscheck
    args.tail = info.profile == "emmc-tail" or args.rescan
    args.reopen = info.profile == "emmc-reopen" or args.tail
    if args.tail_pit and (not args.tail or args.case or args.capture or not args.report):
        parser.error("--tail-pit requires emmc-tail, emmc-rescan, qemu-scsi or qemu-crosscheck, --report and no --case or --capture")
    if args.reopen and args.icount:
        parser.error("Handoff profiles have no timed rounds")
    args.pll = info.profile == "emmc-pll" or args.reopen
    args.observe = info.profile == "emmc-observe" or args.pll
    args.system = info.profile == "emmc-system" or args.overlap or args.observe
    args.crc = info.profile == "emmc-crc" or args.system
    args.verify = info.profile == "emmc-verify" or args.crc
    if bool(args.super_image) != (args.crc and args.case != "sample-absent"):
        parser.error("Provide --super-image only for emmc-crc/emmc-system/qemu-overlap/emmc-observe/emmc-pll/emmc-reopen/emmc-tail/emmc-rescan/qemu-scsi/qemu-crosscheck, except for --case sample-absent")
    if args.guest_counter_hz is not None and (
            not args.observe or args.case != "ok" or not 10**6 <= args.guest_counter_hz <= 10**9):
        parser.error("--guest-counter-hz requires emmc-observe, emmc-pll, emmc-reopen, emmc-tail, emmc-rescan, qemu-scsi or qemu-crosscheck, --case ok and 1 MHz..1 GHz")
    if args.pair_delay and (not args.system or args.observe or not args.icount or not 256 <= args.pair_delay <= 2_000_000):
        parser.error("--pair-delay needs emmc-system or qemu-overlap, --icount and 256..2000000 ticks")
    if args.cache_plugin and (not args.verify or args.case != "ok" or (args.icount and not args.pair_delay)
                              or args.capture or
                              "," in str(args.cache_plugin.resolve())):
        parser.error("Use --cache-plugin with a verified DMA profile and --case ok, with a comma-free path")
    args.gpt9 = info.profile == "emmc-gpt" or args.verify
    if args.icount and args.reopen:
        parser.error("Reopen diagnostics do not measure throughput")
    if args.icount and (not args.gpt9 or args.case != "ok" or not args.report or args.capture):
        parser.error("--icount needs --case ok and --report with a three-round profile, without --capture")
    args.clock = info.profile == "emmc-clock" or args.gpt9
    args.dma = info.profile != "emmc-read"
    args.passed, args.stopped, args.rejected = matrix(info.profile)
    supported = args.passed + tuple(args.stopped) + args.rejected
    if args.case and args.case not in supported:
        parser.error("Fault injection not supported by this image")
    if any(p and p.exists() for p in (args.capture, args.report)):
        parser.error("Use a new report or screenshot path")
    if args.capture and (args.case not in (None, "ok") or args.capture.suffix != ".png"):
        parser.error("Capture needs a nominal run and .png")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        # Execute exactly the bytes inspected above, including in raw FD mode.
        args.firmware = folder / "image.fd"
        args.firmware.write_bytes(binary)
        if args.dtb:
            # Bind the report to the exact unmodified input, like the FD.
            source = args.dtb.read_bytes()
            args.dtb = folder / "input.dtb"
            args.dtb.write_bytes(source)
            origin["dtb_sha256"] = hashlib.sha256(source).hexdigest()
        else:
            origin["dtb_sha256"] = None
        sample = {}
        if args.super_image:
            if args.system:
                data = system_sample(args.super_image)
                sample["factory_snapshot_sha256"] = SYSTEM_SHA256
            else:
                data = load_sample(args.super_image)
                sample["factory_snapshot_sha256"] = sample_report(data)["snapshot_sha256"]
            (folder / "sample.bin").write_bytes(data)
            del data
        machine, entry = folder / "base.dtb", folder / "entry.bin"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                        FIXTURES / "a05m-base.dts"], check=True)
        write_entry(entry)
        cases = (args.case,) if args.case else supported
        if args.tail_pit:
            # The normal fixture has three anchors only. This optional
            # additional run uses 50 numbered entries and synthetic GUIDs.
            from check_pit_layout import factory_rows, dense_table, FACTORY_SHA256
            pit_data = dense_table(factory_rows(args.tail_pit))
            sample["tail_pit_sha256"] = FACTORY_SHA256
            cases = crosscheck.DENSE if args.crosscheck else rescan.DENSE if args.rescan else tail.DENSE
            rows = [run(folder, args, machine, entry, case, level, pit_replay=(pit_data, case))
                    for case in cases for level in (1, 2)]
        else:
            rows = [run(folder, args, machine, entry, case, level) for case in cases for level in (1, 2)]
    if args.report:
        with args.report.open("x", encoding="utf-8") as f:
            json.dump({"hardware_test": False, "firmware_sha256": info.sha256, "profile": info.profile,
                       "test": "synthetic MSDC0, no host disk, no speed claims", "origin": origin, **sample, "cases": rows}, f, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
