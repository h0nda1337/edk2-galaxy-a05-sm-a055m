"""Verify local P16 QEMU reports and produce a timing-free, diskless summary."""

import argparse
from collections import Counter
import json
from pathlib import Path

import check_phone_storage as lab
import reopen_fixture as fixture
from summarize_observe import FIXTURE, RESULTS, checked_rows, digest, expected_inputs
from check_boot_pair import verify_pair
from check_emmc_reopen import parse
from inspect_fd import inspect_fd, require

PROFILE = "emmc-reopen"
TRACE = dict(line_bytes=64, ranges_ending_in_dsb_sy=1 + 417 * 7 + 2, payload_ranges=417,
             payload_ivac_lines=(33 * 2**20 + 4096) // 64,
             ivac_lines=(33 * 2**20 + 4096) // 64 + 417 * 9 + 128,
             civac_lines=(16 * 2**20 + 3 * 4096) // 64 + 417 * 7)


def check(row):
    case, lines = row["case"], row["panel"]
    first = 0x02200199
    require(row["clock"][0] == first and row["clock"][4] == 0, "Unexpected host or gate access")
    require(row["dma_starts"] == row["dma_stops"], "Unbalanced DMA")
    require(("header_bytes" in row) == (case in fixture.PASS), "Unexpected primary header report")
    if row["result"] == "reject":
        require(not lines and not any(row["clock"][1:]) and row["config_after"] == first
                and row["blocks_after"] == 7 and not any(row[k] for k in
                ("ext_csd", "bytes", "reads", "window_requests", "dma_starts", "clock_path_mask",
                 "pll_reads", "reader_commands", "tuning_reads", "handed")), "Access on rejected tree")
        return
    if case in fixture.EARLY:
        require(lines[1].startswith("STOP  " + fixture.EARLY[case]) and not row["handed"] and
                not row["reader_commands"] and not row["tuning_reads"], "Bad preflight failure")
        return
    result = parse(lines)
    stage, fault, reason = fixture.STOP.get(case, (6, 0, "DMA TO PIO 64K OK GPT BOTH OK READ ONLY"))
    require((result["last_step"], result["reader_fault"], result["detail"]) == (stage, fault, reason)
            and result["exception_level"] == row["level"] and row["reader_commands"] == stage
            and result["full_handoff"] == (case in fixture.PASS), "Unexpected final panel")
    require((row["ext_csd"], row["reads"], row["dma_starts"], row["window_requests"]) ==
            (1 + int(stage != 0), 808 + max(0, stage - 1), 417, 802), "Unexpected sector request counts")
    if case in fixture.PASS:
        span = 13 if case == "compact" else 32
        sectors = 1 + 3 + span + 2 + 16 + 1 + 1 + 32 + 1 + span + 128
        require(row["bytes"] == 50 * 2**20 + sectors * 512 and row["config_after"] == first and
                row["blocks_after"] == 7 and row["clock"][2:4] == [1, 1] and row["header_bytes"] == 512 and
                row["handed"] == 1 and row["tuning_reads"] == 12 and row["clock_path_mask"] == 511 and
                row["pll_reads"] == 6, "Incomplete read, register snapshots or restoration")
        require(result["candidate_mib"] == fixture.ROOM.get(case, (448, 0))[0] and
                result["primary_slots"] == (50 if case == "compact" else 128) and
                result["secondary_header_bytes"] == (92 if case == "tail-92" else 512), "Wrong test geometry")


def summarize_handoff(args, profile, validate_row):
    tar, rollback = args.diagnostic.read_bytes(), args.restore.read_bytes()
    stock, fd = args.stock_boot.read_bytes(), args.release.read_bytes()
    info = verify_pair(stock, fd, tar, rollback, profile)
    debug = inspect_fd(args.debug.read_bytes())
    require(debug.profile == profile, "Wrong DEBUG profile")
    hashes = {"RELEASE": info.sha256, "DEBUG": debug.sha256}
    dtb = json.loads((RESULTS / "a05-hs400-board.json").read_bytes())["dtb_sha256"]
    inputs = expected_inputs(hashes, digest(tar), dtb)
    model = digest(FIXTURE.read_bytes())
    totals, unique = Counter(), {}
    for row in checked_rows(args.matrix, inputs, model, False, profile):
        validate_row(row)
        key = (row["level"], row["case"])
        require(unique.setdefault(key, row) == row, "State differs between images or trees")
        totals[row["result"]] += 1
    traces = list(checked_rows(args.cache, inputs, model, True, profile))
    for row in traces:
        require(row.pop("cache_trace") == TRACE and row.pop("requested_counter_hz") == 13000000,
                "Different cache profile")
        require(unique[row["level"], "ok"] == row, "Cache run changed the handoff")
    passed, stopped, rejected = lab.matrix(profile)
    nominal = unique[1, "ok"]
    return dict(profile=profile, hardware_test=False,
                test="QEMU synthetic card with local reference bytes, no throughput or latency",
                firmware_sha256=hashes, fixture_sha256=model, dtb_sha256=dtb,
                diagnostic_boot_sha256=digest(lab.read_boot_only(tar)), diagnostic_tar_sha256=digest(tar),
                rollback_boot_sha256=digest(stock), rollback_tar_sha256=digest(rollback),
                factory_snapshot_sha256=lab.SYSTEM_SHA256, levels=[1, 2],
                trees=["a05m-base", "A055MUBUGDZB2 + DTBO 0"],
                inputs=["RELEASE FD", "DEBUG FD", "RELEASE from boot-only TAR"],
                cases_per_input_per_tree=len(unique), runs_verified=sum(totals.values()), outcomes=totals,
                completed=passed, stopped=stopped, rejected_before_mmio=rejected,
                nominal=nominal, trace_runs=len(traces), requested_counter_hz=13000000, cache_trace=TRACE)


def summarize(args):
    return summarize_handoff(args, PROFILE, check)


def main(report=summarize, description=__doc__, *, dense=False):
    cli = argparse.ArgumentParser(description=description)
    for name in ("release", "debug", "diagnostic", "restore", "stock-boot"):
        cli.add_argument("--" + name, type=Path, required=True)
    if dense:
        cli.add_argument("--dense", type=Path, required=True)
    for name in ("matrix", "cache"):
        cli.add_argument("--" + name, type=Path, nargs=6, required=True)
    try:
        print(json.dumps(report(cli.parse_args()), indent=2))
    except (ValueError, OSError, KeyError, TypeError, IndexError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    main()
