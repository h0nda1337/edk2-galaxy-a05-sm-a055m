"""Audit QX1 descriptors, cross-checks and PIO rereads on the synthetic card."""

import argparse
from collections import Counter
import json
from pathlib import Path

import check_phone_storage as lab
import crosscheck_fixture as fixture
from boot_target import FACTORY_SHA256
from inspect_fd import inspect_fd, require
from summarize_observe import FIXTURE, RESULTS, checked_rows, digest
from summarize_reopen import TRACE as BASE_TRACE

PROFILE = "qemu-crosscheck"
# Eight additional page transfers, each with a full clean/invalidate before
# the descriptor, the two sentinel lines and the usual guarded reception.
TRACE = dict(BASE_TRACE)
for field, extra in (
    ("ranges_ending_in_dsb_sy", 8),
    ("payload_ranges", 1),
    ("payload_ivac_lines", 64),
    ("ivac_lines", 73),
    ("civac_lines", 71),
):
    TRACE[field] += 8 * extra
COLUMNS = set(
    """level case result ext_csd reads window_requests bytes clock_path_mask pll_reads
    panel reader_commands tuning_reads handed model_magic bad_mmio dma_state clock config_after
    blocks_after dma_starts dma_stops""".split()
)
FAULTS = (
    *fixture.TAGS,
    *fixture.DIFF,
    *fixture.READ_FAULTS,
    "s18-flip6",
    "s18-flip7",
    "s18-flip8",
    "s18-stale",
    "s18-io39",
    "restore-addr",
    "undo",
)


def verify(row, *, dense=False):
    case = row["case"]
    fields = COLUMNS | ({"header_bytes"} if case in fixture.PASS else set())
    require(set(row) == fields, "Unexpected fields in crosscheck run")
    for k in fields - {"case", "result", "panel", "clock", "dma_state"}:
        require(type(row[k]) is int and row[k] >= 0, f"Invalid {k}")
    for k, n in (("clock", 6), ("dma_state", 4)):
        require(
            type(row[k]) is list
            and len(row[k]) == n
            and all(type(v) is int and 0 <= v <= 0xFFFFFFFF for v in row[k]),
            f"Invalid {k}",
        )
    require(case in supported(), "Unexpected test case")
    require(
        type(row["panel"]) is list and all(type(s) is str and len(s) <= 60 for s in row["panel"]),
        "Invalid panel",
    )
    case, lines = row["case"], row["panel"]
    require(row["level"] in (1, 2), "Unexpected CPU level")
    rejected = row["result"] == "reject"
    require(
        row["result"]
        == (
            "read"
            if case in fixture.PASS
            else "stop"
            if case in fixture.STOP or case in fixture.EARLY
            else "reject"
        ),
        "Outcome mismatch",
    )
    require(
        ("header_bytes" in row) == (case in fixture.PASS) and row.get("header_bytes", 512) == 512,
        "Unexpected primary header report",
    )
    require(row["bytes"] % 4 == 0 and len(row["clock"]) == 6, "Incomplete register totals")
    counters = (
        row["model_magic"],
        row["bad_mmio"],
        row["ext_csd"],
        row["reads"],
        row["window_requests"],
        row["bytes"] // 4,
        row["config_after"],
        row["blocks_after"],
    )
    dma = [row["dma_starts"], row["dma_stops"], *row["dma_state"]]
    side = [row["reader_commands"], row["tuning_reads"], row["handed"]]
    fixture.check(
        case,
        row["level"],
        lines,
        counters,
        dma,
        row["clock"],
        side,
        row["clock_path_mask"],
        row["pll_reads"],
        rejected,
        dense=dense,
    )

    if rejected or case in fixture.EARLY:
        require(not row["reader_commands"], "Unexpected backend command")
        return "preflight"
    require(lines[0].startswith("A05QX1 "), "Unexpected crosscheck image")
    return "compared" if row["reader_commands"] >= 40 else "before_compare"


def supported():
    a, b, c = lab.matrix(PROFILE)
    return {*a, *b, *c}


def summarize(args):
    hashes = {}
    for kind, path in (("RELEASE", args.release), ("DEBUG", args.debug)):
        info = inspect_fd(path.read_bytes())
        require(info.profile == PROFILE, "Only QX1 firmware is accepted")
        hashes[kind] = info.sha256
    require(hashes["RELEASE"] != hashes["DEBUG"], "Expected two distinct builds")
    dtb = json.loads((RESULTS / "a05-hs400-board.json").read_bytes())["dtb_sha256"]
    model = digest(FIXTURE.read_bytes())
    inputs = {("fd", h, tree): h for h in hashes.values() for tree in (None, dtb)}
    totals, phases, unique = Counter(), Counter(), {}
    for row in checked_rows(args.matrix, inputs, model, False, PROFILE):
        n = verify(row)
        key = (row["level"], row["case"])
        require(unique.setdefault(key, row) == row, "Report differs between firmware builds or trees")
        totals[row["result"]] += 1
        phases[n] += 1

    traces = list(checked_rows(args.cache, inputs, model, True, PROFILE))
    for row in traces:
        require(
            row.pop("cache_trace") == TRACE and row.pop("requested_counter_hz") == 13000000,
            "Cache profile changed",
        )
        require(
            verify(row) == "compared" and unique[row["level"], "ok"] == row,
            "Cache run changed the result",
        )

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
        test="QEMU synthetic MSDC, two DMA passes over the backup entry array and three PIO rereads. No timings.",
        firmware_sha256=hashes,
        fixture_sha256=model,
        dtb_sha256=dtb,
        factory_snapshot_sha256=lab.SYSTEM_SHA256,
        levels=[1, 2],
        trees=["a05m-base", "A055MUBUGDZB2 + DTBO 0"],
        inputs=["RELEASE FD", "DEBUG FD"],
        backup=dict(
            lba=122142687,
            blocks=32,
            block_bytes=512,
            dma_page_order=[0, 1, 2, 3, 3, 1, 2, 0],
            pio_commands={"CMD18": 2, "CMD17": 32},
        ),
        matrix_runs=sum(totals.values()),
        matrix_outcomes=totals,
        matrix_runs_by_phase=phases,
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
