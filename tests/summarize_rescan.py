"""Audit six P18 matrices and six cache traces. No timing or physical-device claims."""

import json

import rescan_fixture as fixture
from boot_target import FACTORY_SHA256
from check_emmc_rescan import parse
from inspect_fd import require
from summarize_reopen import main, summarize_handoff

PROFILE = "emmc-rescan"


def check(row, *, dense=False, scsi=False):
    case, lines = row["case"], row["panel"]
    require(row["level"] in (1, 2), "Unexpected CPU level")
    rejected = row["result"] == "reject"
    require(row["result"] == ("read" if case in fixture.PASS else "stop" if case in fixture.STOP or
                              case in fixture.EARLY else "reject"), "Outcome mismatch")
    require(("header_bytes" in row) == (case in fixture.PASS) and row.get("header_bytes", 512) == 512,
            "Unexpected primary header report")
    require(row["bytes"] % 4 == 0 and len(row["clock"]) == 6, "Incomplete register totals")
    counters = (row["model_magic"], row["bad_mmio"], row["ext_csd"], row["reads"],
                row["window_requests"], row["bytes"] // 4, row["config_after"], row["blocks_after"])
    dma = [row["dma_starts"], row["dma_stops"], *row["dma_state"]]
    side = [row["reader_commands"], row["tuning_reads"], row["handed"]]
    fixture.check(case, row["level"], lines, counters, dma, row["clock"], side,
                  row["clock_path_mask"], row["pll_reads"], rejected, dense=dense, scsi=scsi)
    if not rejected and case not in fixture.EARLY:
        # Check the QS1 tag and CDB count above before reusing the P18 grammar.
        # Never teach the physical panel parser to accept a QEMU-only panel.
        if scsi:
            lines = [lines[0].split(" CDB")[0].replace("A05QS1", "A05P18"), *lines[1:]]
        result = parse(lines)
        require(result["full_handoff"] == (case in fixture.PASS) and
                result["last_step"] == row["reader_commands"], "Unexpected final panel")


def summarize(args):
    summary = summarize_handoff(args, PROFILE, check)
    data = json.loads(args.dense.read_bytes())
    require(data["tail_pit_sha256"] == FACTORY_SHA256 and data["hardware_test"] is False and
            data["profile"] == PROFILE and data["firmware_sha256"] == summary["firmware_sha256"]["RELEASE"]
            and data["factory_snapshot_sha256"] == summary["factory_snapshot_sha256"] and
            data["origin"] == dict(format="boot-tar", input_sha256=summary["diagnostic_tar_sha256"],
                                   fixture_sha256=summary["fixture_sha256"], dtb_sha256=summary["dtb_sha256"]),
            "Wrong dense layout inputs")
    rows = data["cases"]
    require([(r["case"], r["level"]) for r in rows] ==
            [(k, l) for k in fixture.DENSE for l in (1, 2)], "Missing dense replay")
    for row in rows:
        check(row, dense=True)
    summary["dense"] = dict(factory_pit_sha256=FACTORY_SHA256, runs=len(rows), numbered_partitions=50,
                            identifiers="synthetic", nominal=rows[0],
                            panels={r["case"]: r["panel"] for r in rows if r["level"] == 1})
    return summary


if __name__ == "__main__":
    main(summarize, __doc__, dense=True)
