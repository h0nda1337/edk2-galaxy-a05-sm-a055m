"""Check the twelve local P14 or P15 reports and emit a diskless, timing-free summary."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import check_phone_storage as lab
from check_boot_pair import verify_pair
from inspect_fd import inspect_fd, require
from system_read_report import CRC, WINDOW, SYSTEM_LBA, FIRST, PAGE

PROFILE = "emmc-observe"
RESULTS = lab.ROOT / "docs/results"
FIXTURE = lab.FIXTURES / "a05-msdc.inc"
FAULT_KEYS = ("result", "reads", "bytes", "window_requests", "dma_starts", "dma_stops", "clock_path_mask")


def digest(data):
    return sha256(data).hexdigest()


def expected_inputs(sha, archive, dtb):
    require(sha["RELEASE"] != sha["DEBUG"], "Expected distinct firmware builds")
    return {(fmt, origin, tree): binary
            for tree in (None, dtb)
            for fmt, origin, binary in (("fd", sha["RELEASE"], sha["RELEASE"]),
                                        ("fd", sha["DEBUG"], sha["DEBUG"]),
                                        ("boot-tar", archive, sha["RELEASE"]))}


def checked_rows(paths, inputs, fixture, cache, profile=PROFILE):
    missing = inputs.copy()
    passed, stopped, rejected = lab.matrix(profile)
    cases = ("ok",) if cache else (*passed, *stopped, *rejected)
    names = [(case, level) for case in cases for level in (1, 2)]
    for path in paths:
        data = json.loads(path.read_bytes())
        origin = data["origin"]
        key = origin["format"], origin["input_sha256"], origin["dtb_sha256"]
        require(key in missing and data["firmware_sha256"] == missing.pop(key),
                "Unexpected or repeated firmware and tree pair")
        require(data["profile"] == profile and data["hardware_test"] is False and
                data["factory_snapshot_sha256"] == lab.SYSTEM_SHA256 and origin["fixture_sha256"] == fixture,
                "Mixed profile, snapshot or emulator fixture")
        require([(r["case"], r["level"]) for r in data["cases"]] == names,
                "Incomplete or duplicated run")
        for row in data["cases"]:
            case = row["case"]
            expected = "read" if case in passed else "stop" if case in stopped else "reject"
            require(row["result"] == expected and ("cache_trace" in row) == cache and
                    "estimated_guest_instructions" not in row, "Unexpected outcome or trace mode")
            if profile == "emmc-pll":
                if expected == "read":
                    size = {"header96": 96, "header512": 512}.get(case, 92)
                    require(row["header_bytes"] == size and row["pll_reads"] == 6 and
                            row["clock_path_mask"] == 511, "Incomplete P15 observation")
                else:
                    require("header_bytes" not in row, "Committed a header despite a failure")
                    required = {0: 0, 7: 2, 63: 4, 511: 6}[row["clock_path_mask"]]
                    if case in lab.obs.BEFORE + lab.obs.AFTER + lab.obs.PLL_PATH:
                        required -= 2
                    require(row["pll_reads"] == required and (expected != "reject" or not required),
                            "Unexpected P15 register reads")
            yield row
    require(not missing, "Incomplete set of reports")


def summarize(options):
    profile = getattr(options, "profile", PROFILE)
    pll = profile == "emmc-pll"
    fd, debug = options.release.read_bytes(), options.debug.read_bytes()
    tar, restore = options.diagnostic.read_bytes(), options.restore.read_bytes()
    release = verify_pair(options.stock_boot.read_bytes(), fd, tar, restore, profile)
    info = inspect_fd(debug)
    require(info.profile == profile, "Wrong DEBUG profile")
    hashes = {"RELEASE": release.sha256, "DEBUG": info.sha256}
    dtb = json.loads((RESULTS / "a05-hs400-board.json").read_bytes())["dtb_sha256"]
    inputs = expected_inputs(hashes, digest(tar), dtb)
    fixture = digest(FIXTURE.read_bytes())
    counts, groups, rates = Counter(), {}, set()
    passed, stopped, rejected = lab.matrix(profile)
    for row in checked_rows(options.matrix, inputs, fixture, False, profile):
        case = row["case"]
        counts[row["result"]] += 1
        if row["result"] == "read":
            rates.add(row["guest_counter_hz"])
        if (case == "ok" or case in lab.SAMPLE_STOP or case in lab.TIMED_STOP or
                case in lab.obs.STOP or case in lab.obs.PLL_STOP):
            sample = {field: row[field] for field in FAULT_KEYS}
            if pll:
                sample["pll_reads"] = row["pll_reads"]
            if case == "ok":
                sample.pop("result")
                sample.update({k: row[k] for k in ("ext_csd", "config_after", "blocks_after")})
                fields = ("cfg_before", "host_mmio_writes", "ckpdn_set", "ckpdn_clear", "gate_reads")
                sample.update(zip(fields, row["clock"][:5], strict=True))
            require(groups.setdefault(case, sample) == sample, "Different counters across runs")
    traces = list(checked_rows(options.cache, inputs, fixture, True, profile))
    cache_hz = {r["guest_counter_hz"] for r in traces}
    require(len(rates) == len(cache_hz) == 1 and rates != cache_hz and 13_000_000 in cache_hz,
            "Expected two distinct guest counter rates, 13 MHz for cache runs")
    cache = [r["cache_trace"] for r in traces]
    require(len(cache) == 12 and all(item == cache[0] for item in cache), "Inconsistent cache reports")
    extra = {"pll_faults": {k: groups[k] for k in lab.obs.PLL_STOP}} if pll else {}
    return dict(profile=profile, hardware_test=False, **extra,
                test="Synthetic MSDC0 and factory EROFS samples, no physical timing",
                firmware_sha256=hashes, diagnostic_boot_sha256=digest(lab.read_boot_only(tar)),
                diagnostic_tar_sha256=digest(tar), rollback_tar_sha256=digest(restore),
                fixture_sha256=fixture, dtb_sha256=dtb, trees=["a05m-base", "A055MUBUGDZB2 + DTBO 0"],
                levels=[1, 2], inputs=["RELEASE FD", "DEBUG FD", "RELEASE from boot-only TAR"],
                cases_per_input_per_tree=2*(len(passed) + len(stopped) + len(rejected)),
                runs_verified=sum(counts.values()), outcomes=counts, nominal_per_run=groups["ok"],
                completed=passed, stop_messages=stopped, rejected_before_mmio=rejected,
                factory_snapshot_sha256=lab.SYSTEM_SHA256,
                expected_crc32=dict(linear_16MiB=CRC[0], random_1MiB=CRC[1]),
                window_first_lba_factory=SYSTEM_LBA + FIRST*PAGE//512, window_bytes=WINDOW,
                shared_faults={k: groups[k] for k in lab.SAMPLE_STOP},
                timed_faults={k: groups[k] for k in lab.TIMED_STOP},
                observation_faults={k: groups[k] for k in lab.obs.STOP},
                pio_reference_snapshot_bytes=17*2**20, dma_replay_compared_bytes=33*2**20,
                timed_bytes_compared=99*2**20, timed_reads_per_round=400, rounds=3,
                matrix_guest_counter_hz=rates.pop(), cache_guest_counter_hz=cache_hz.pop(),
                cache_runs=len(cache), cache_trace=cache[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=(PROFILE, "emmc-pll"), default=PROFILE)
    for name in ("release", "debug", "diagnostic", "restore", "stock-boot"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("matrix", "cache"):
        parser.add_argument("--" + name, required=True, nargs=6, type=Path)
    try:
        print(json.dumps(summarize(parser.parse_args()), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
