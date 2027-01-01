"""Audit QS1 against the synthetic card model, with no boot archives or hardware input."""

import argparse
from collections import Counter
import json
from pathlib import Path

import check_phone_storage as lab
import rescan_fixture as fixture
from boot_target import FACTORY_SHA256
from inspect_fd import inspect_fd, require
from summarize_observe import FIXTURE, RESULTS, checked_rows, digest
from summarize_reopen import TRACE
from summarize_rescan import check

PROFILE = "qemu-scsi"
COLUMNS = set(
    """level case result ext_csd reads window_requests bytes clock_path_mask pll_reads
    panel reader_commands tuning_reads handed model_magic bad_mmio dma_state clock config_after
    blocks_after dma_starts dma_stops""".split()
)
FAULTS = (
    "missing-scsi-tag",
    "valued-scsi-tag",
    "pio-crc",
    "changed-sample",
    "s18-stale",
    "s18-io43",
    "s18-flip43",
    "undo",
)


def verify(row, *, dense=False):
    case = row["case"]
    fields = COLUMNS | ({"header_bytes"} if case in fixture.PASS else set())
    require(set(row) == fields, "Unexpected fields in SCSI run")
    for k in fields - {"case", "result", "panel", "clock", "dma_state"}:
        require(type(row[k]) is int and row[k] >= 0, f"Invalid {k}")
    for k, n in (("clock", 6), ("dma_state", 4)):
        require(
            type(row[k]) is list
            and len(row[k]) == n
            and all(type(v) is int and 0 <= v <= 0xFFFFFFFF for v in row[k]),
            f"Invalid {k}",
        )
    check(row, scsi=True, dense=dense)
    if row["result"] == "reject" or case in fixture.EARLY:
        require(not row["reader_commands"], "Unexpected backend command")
        return 0
    return int(row["panel"][0].split(" CDB")[1])


def summarize(args):
    hashes = {}
    for kind, path in (("RELEASE", args.release), ("DEBUG", args.debug)):
        info = inspect_fd(path.read_bytes())
        require(info.profile == PROFILE, "Only QS1 firmware is accepted")
        hashes[kind] = info.sha256
    require(hashes["RELEASE"] != hashes["DEBUG"], "Expected two distinct builds")
    dtb = json.loads((RESULTS / "a05-hs400-board.json").read_bytes())["dtb_sha256"]
    model = digest(FIXTURE.read_bytes())
    inputs = {("fd", h, tree): h for h in hashes.values() for tree in (None, dtb)}
    totals, cdb, unique = Counter(), Counter(), {}
    for row in checked_rows(args.matrix, inputs, model, False, PROFILE):
        n = verify(row)
        key = (row["level"], row["case"])
        require(unique.setdefault(key, row) == row, "Report differs between firmware builds or trees")
        totals[row["result"]] += 1
        cdb[n] += 1

    traces = list(checked_rows(args.cache, inputs, model, True, PROFILE))
    for row in traces:
        require(
            row.pop("cache_trace") == TRACE and row.pop("requested_counter_hz") == 13000000,
            "Cache profile changed",
        )
        require(verify(row) == 2 and unique[row["level"], "ok"] == row, "Cache run changed the result")

    data = json.loads(args.dense.read_bytes())
    release = hashes["RELEASE"]
    require(
        data["profile"] == PROFILE
        and data["hardware_test"] is False
        and data["factory_snapshot_sha256"] == lab.SYSTEM_SHA256
        and data["tail_pit_sha256"] == FACTORY_SHA256
        and data["firmware_sha256"] == release
        and data["origin"]
        == dict(format="fd", input_sha256=release, dtb_sha256=dtb, fixture_sha256=model),
        "Wrong inputs for dense replay",
    )
    rows = data["cases"]
    require(
        [(r["case"], r["level"]) for r in rows]
        == [(k, level) for k in fixture.DENSE for level in (1, 2)],
        "Missing dense case",
    )
    for row in rows:
        verify(row, dense=True)
    passed, stopped, rejected = lab.matrix(PROFILE)
    return dict(
        profile=PROFILE,
        hardware_test=False,
        test="QEMU synthetic MSDC, two bounded reads through the portable SCSI decoder. No Windows guest or timings.",
        firmware_sha256=hashes,
        fixture_sha256=model,
        dtb_sha256=dtb,
        factory_snapshot_sha256=lab.SYSTEM_SHA256,
        levels=[1, 2],
        trees=["a05m-base", "A055MUBUGDZB2 + DTBO 0"],
        inputs=["RELEASE FD", "DEBUG FD"],
        window=dict(lba=7563264, blocks=128, block_bytes=512, steps={"READ(10)": 4, "READ(16)": 43}),
        matrix_runs=sum(totals.values()),
        matrix_outcomes=totals,
        matrix_runs_by_verified_cdb={str(k): cdb[k] for k in (0, 1, 2)},
        completed=passed,
        stopped=list(stopped),
        rejected_before_mmio=rejected,
        nominal=unique[1, "ok"],
        faults={case: unique[1, case] for case in FAULTS},
        trace_runs=len(traces),
        requested_counter_hz=13000000,
        cache_trace=TRACE,
        dense=dict(
            factory_pit_sha256=FACTORY_SHA256,
            identifiers="synthetic",
            runs=len(rows),
            nominal=rows[0],
            panels={r["case"]: r["panel"] for r in rows if r["level"] == 1},
        ),
        total_runs=sum(totals.values()) + len(traces) + len(rows),
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("release", "debug", "dense"):
        cli.add_argument("--" + name, type=Path, required=True)
    for name in ("matrix", "cache"):
        cli.add_argument("--" + name, type=Path, required=True, nargs=4)
    try:
        print(json.dumps(summarize(cli.parse_args()), indent=2))
    except (ValueError, OSError, KeyError, TypeError, IndexError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    main()
