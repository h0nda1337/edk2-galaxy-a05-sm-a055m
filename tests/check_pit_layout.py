"""Replay the observed A05 clock state with synthetic GPTs based on the factory PIT.

The PIT supplies the 50 numbered partitions. It cannot supply an installed GPT
header, GUIDs or the current end of userdata. Never open a block device, read
partition contents, export table bytes or generate an image for flashing.
"""

import argparse
from collections import Counter
from contextlib import redirect_stdout
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

import check_phone_storage as lab
import gpt_fixture as gpt
from boot_target import check_pit, ENTRY, FACTORY_SHA256, HEADER, TABLE_END
from check_dxe_code import inspect_code, compare

RESULTS = lab.ROOT / "docs/results"
SECTORS = 122142720
LAST = SECTORS - 34
FIRST = 8192
USERDATA = 21979136
SLOT = struct.Struct("<16s16sQQQ72s")
PROFILES = ("emmc-clock", "emmc-gpt")
OBSERVERS = ("emmc-observe", "emmc-pll")
CONTROL = ("ok", "first-8192", "shorter-data", "compact")
ALT = {"pit-sgpt-base": 61000000, "pit-sgpt-end": 61000032}
ENTRY_FAULTS = ("wrong-boot", "wrong-super", "wrong-userdata", "blank-slot", "boot-overlap",
                "under", "over", "reversed", "wide-tail")
CASES = (*CONTROL, *gpt.VARIANT, *ALT, *gpt.FLAGS, "bad-gpt", "bad-array", *ENTRY_FAULTS)


def dense_table(rows, last=LAST):
    """Create 50 test entries with synthetic identifiers. No disk I/O."""
    if len(rows) != 50 or not USERDATA <= last <= LAST:
        raise ValueError("Invalid simulated storage geometry")
    table = lab.make_table("ok")
    table[1024:34*512] = bytes(32*512)
    expected = FIRST
    for pos, (number, start, length, name) in enumerate(rows, 1):
        if (pos != number or start != expected or (pos == 50) != (length == 0) or
                length < 0 or not name or len(name) > 31 or not name.isascii() or not name.isprintable()):
            raise ValueError("Invalid numbered factory entry")
        if pos == 50 and (name, start) != ("userdata", USERDATA):
            raise ValueError("Missing variable-length entry")
        end = start + length - 1 if length else last
        SLOT.pack_into(table, 1024 + (pos - 1)*SLOT.size, b"synthetic", struct.pack("<I", pos),
                       start, end, 0, name.encode("utf-16le"))
        expected = end + 1
    struct.pack_into("<Q", table, 512 + 48, last)
    struct.pack_into("<I", table, 512 + 88, zlib.crc32(table[1024:34*512]))
    return seal(table)


def seal(table):
    struct.pack_into("<I", table, 528, 0)
    struct.pack_into("<I", table, 528, zlib.crc32(table[512:604]))
    return table


def factory_rows(path):
    if not path.is_file() or path.stat().st_size != 7800:
        raise ValueError("Expected a regular file with the original factory PIT")
    data = path.read_bytes()
    if check_pit(data, storage=True) != "factory":
        raise ValueError("Only the pinned CSC factory PIT is supported")
    records = list(ENTRY.iter_unpack(data[HEADER.size:TABLE_END]))
    if ([r[2] for r in records[:4]] != [80, 70, 71, 72] or
            records[-1][2] != 73 or records[-1][5:7] != (ALT["pit-sgpt-base"], 33)):
        raise ValueError("Unexpected layout outside numbered entries")
    return [(r[2], r[5], r[6], r[9].split(b"\0", 1)[0].decode("ascii")) for r in records[4:54]]


def simulate(rows, case):
    if case not in CASES:
        raise ValueError("Unknown layout experiment")
    table = dense_table(rows, LAST - 2048 if case == "shorter-data" else LAST)
    if case in ALT:
        # A PIT layout coordinate is NOT evidence of a secondary GPT location.
        struct.pack_into("<Q", table, 512 + 32, ALT[case])
        return seal(table)
    if case == "first-8192":
        struct.pack_into("<Q", table, 512 + 40, FIRST)
        return seal(table)
    if case in ("bad-gpt", "bad-crc", "bad-array"):
        table[{"bad-gpt": 512, "bad-crc": 528, "bad-array": 1100}[case]] ^= 1
        return table
    if case in ("wrong-super", "wrong-userdata"):
        # Shift only the anchor start. Leave all other entries intact.
        off = 1024 + (gpt.INDEX[case] - 1) * SLOT.size + 32
        struct.pack_into("<Q", table, off, struct.unpack_from("<Q", table, off)[0] + 1)
    return gpt.variant(table, case)


def expected(profile, case):
    """Select the existing assertion family, independently of the injected bytes."""
    if profile not in (*PROFILES, *OBSERVERS) or case not in CASES:
        raise ValueError("Unknown diagnostic or case")
    if profile in ("emmc-gpt", *OBSERVERS):
        if case in ALT:
            return "gated-observed-alt"
        return "ok" if case in CONTROL and case != "compact" else case
    if case in CONTROL or case == "boot-overlap":
        # The previous implementation only tested conflicts with super.
        return "ok"
    if case == "bad-crc":
        return "bad-crc"
    if case in ("wrong-boot", "wrong-super", "wrong-userdata", "blank-slot", "bad-array"):
        return "bad-array"
    if case in ("under", "over", "reversed", "first-large"):
        return "overlap"
    return "bad-gpt"


def check_stop(row, profile, key, observed):
    """Require the precise stop point and the original host state."""
    if (row["window_requests"] or row["dma_starts"] or row["dma_stops"] or
            row["clock"][0] != 0x02200199 or row["config_after"] != 0x02200199 or
            row["blocks_after"] != 7 or row["clock"][2:5] != [1, 1, 0] or row["ext_csd"] != 1):
        raise ValueError("Access beyond the stop point or host state not restored")
    reason = lab.matrix(profile)[1][key]
    read_array = reason in ("GPT ENTRIES", "GPT CONFLICT", "GPT ARRAY CRC", "GPT RANGE",
                            "GPT OVERLAP", "GPT ANCHOR", "GPT EXTENSION")
    extra = 2 if profile in OBSERVERS else 0
    if (row["reads"] - extra, row["bytes"] - extra*512) != ((2, 34*512) if read_array else (1, 2*512)):
        raise ValueError("Unexpected sector access before the stop")
    if profile == "emmc-clock":
        if (row["panel"] == observed) != (reason == "GPT LAYOUT"):
            raise ValueError("Inconsistent reproduction of the four observed lines")
        return dict(stop=reason, matches_observed_panel=row["panel"] == observed)
    if key == "bad-gpt":
        if not row["panel"][3].endswith("SET 1 BACK 1"):
            raise ValueError("Failed to restore after invalid signature")
        return dict(stop=reason)
    panel = lab.decode_gpt(row["panel"])
    if not panel["output_requested"] or not panel["host_restored"]:
        raise ValueError("Missing gated clock or restoration flag")
    return dict(stop=reason, flags=f"{gpt.FLAGS.get(key, 0):04X}", index=panel["entry"] or 0)


def exercise(folder, options, machine, entry, rows, profile, observed):
    observing = profile in OBSERVERS
    binary = getattr(options, profile.removeprefix("emmc-")).read_bytes()
    code = inspect_code(binary, profile)
    reference = json.loads((RESULTS / f"{profile}-code.json").read_bytes())
    same = compare(code, reference)
    firmware = folder / "image.fd"
    firmware.write_bytes(binary)
    passed, stopped, _ = lab.matrix(profile)
    keys = {case: expected(profile, case) for case in CASES}
    args = argparse.Namespace(firmware=firmware, clock=True, dma=True, gpt9=profile != "emmc-clock",
                              verify=observing, crc=observing, system=observing, observe=observing,
                              pll=profile == "emmc-pll",
                              overlap=False, icount=False,
                              pair_delay=0, cache_plugin=None, capture=None, a05_emulator=options.a05_emulator,
                              passed=tuple(case for case in CASES if keys[case] in passed), rejected=())
    totals = Counter()
    checks = {}
    for case, key in keys.items():
        if key not in passed and key not in stopped:
            raise ValueError(f"Missing assertions for {profile} {case}")
        table = simulate(rows, case)
        outputs = []
        for tree in (None, options.dtb):
            args.dtb = tree
            for level in (1, 2):
                with redirect_stdout(sys.stderr):
                    row = lab.run(folder, args, machine, entry, case, level, pit_replay=(table, key))
                totals[row["result"]] += 1
                if row["result"] == "stop":
                    outputs.append(check_stop(row, profile, key, observed))
                elif (row["result"] == "read" and row["clock"][0] == row["config_after"] == 0x02200199
                      and row["clock"][2:5] == [1, 1, 0]):
                    extra = {}
                    if args.pll:
                        if row["pll_reads"] != 6 or row["clock_path_mask"] != 511:
                            raise ValueError("Missing snapshots for the observed configuration")
                        extra = dict(header_bytes=row["header_bytes"], pll_reads=row["pll_reads"])
                    outputs.append(dict(read=True, dma_starts=row["dma_starts"], **extra))
                else:
                    raise ValueError("Unexpected simulated clock transition")
        if len(outputs) != 4 or any(item != outputs[0] for item in outputs):
            raise ValueError(f"Different outcomes across DT and EL for {profile} {case}")
        checks[case] = outputs[0]
    return dict(firmware_sha256=code["fd_sha256"], matches_archived_fd=same,
                runs_verified=sum(totals.values()), outcomes=dict(totals), layouts=checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("pit", "dtb", "a05-emulator"):
        parser.add_argument("--" + key, required=True, type=Path)
    for name in (*PROFILES, *OBSERVERS):
        parser.add_argument("--" + name.removeprefix("emmc-"), type=Path, help=f"Local {name} FD")
    parser.add_argument("--super-image", type=Path, help="Local stock sparse super for --observe or --pll")
    options = parser.parse_args()
    supplied = {p: getattr(options, p.removeprefix("emmc-")) for p in (*PROFILES, *OBSERVERS)}
    profiles = {p: path for p, path in supplied.items() if path}
    if not profiles:
        parser.error("Supply at least one firmware profile")
    if any(p in OBSERVERS for p in profiles) != bool(options.super_image):
        parser.error("Supply --super-image exactly when testing --observe or --pll")
    for path in (options.dtb, *profiles.values()):
        if not path.is_file() or not 0 < path.stat().st_size <= 4*2**20:
            parser.error("Expected regular firmware and device tree files")
    rows = factory_rows(options.pit)
    observed = json.loads((RESULTS / "a05-clock-panel.json").read_bytes())["lines"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        source = options.dtb.read_bytes()
        options.dtb = folder / "input.dtb"
        options.dtb.write_bytes(source)
        machine, entry = folder / "base.dtb", folder / "entry.bin"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", machine,
                        lab.FIXTURES / "a05m-base.dts"], check=True)
        lab.write_entry(entry)
        if options.super_image:
            (folder / "sample.bin").write_bytes(lab.system_sample(options.super_image))
        reports = {p: exercise(folder, options, machine, entry, rows, p, observed) for p in profiles}
    print(json.dumps(dict(hardware_test=False, factory_pit_sha256=FACTORY_SHA256, numbered_entries=len(rows),
                          synthetic=True, sectors=SECTORS, assumed_last_lba=[LAST, LAST - 2048],
                          observed_cfg="02200199", trees=["a05m-base", "input DTB"],
                          input_dtb_sha256=hashlib.sha256(source).hexdigest(),
                          levels=[1, 2], profiles=reports), indent=2))


if __name__ == "__main__":
    main()
