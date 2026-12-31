"""Independent expectations for the read-only A05P14/P15 snapshots and CMD17 replays."""

import gpt_fixture as gpt

PASS = ("drive", "other-selector")
BEFORE = ("source-before-dma", "gate-before-dma")
AFTER = ("source-after-dma", "gate-after-dma")
HEADER = {"empty-header": "GPT ALL ZERO", "erased-header": "GPT ALL FF",
          "header-second": "GPT UNSTABLE 2", "header-third": "GPT UNSTABLE 3"}
STOP = {**HEADER, **dict.fromkeys(BEFORE + AFTER, "CLOCK PATH CHANGED")}


PLL_PASS = ("pll-split", "pll-noise")
PLL_PATH = ("pll-source", "pll-gated")
PLL_FIRST = ("pll-zero", "pll-bad")
PLL_BEFORE = ("pll-change-before", "pll-div-before")
PLL_AFTER = ("pll-change-after", "pll-div-after", "pll-post-after")
PLL_STOP = {**dict.fromkeys(PLL_PATH, "PLL SOURCE"), **dict.fromkeys(PLL_FIRST, "PLL INVALID"),
            **dict.fromkeys(PLL_BEFORE + PLL_AFTER, "PLL CHANGED")}
PLL_DT = ("pll-absent", "pll-disabled", "pll-moved", "pll-size", "pll-cells", "pll-compatible",
          "pll-handle", "pll-remap", "osc-absent", "osc-disabled", "osc-rate", "osc-compatible", "osc-cells")


def header(case, initial, qualified, pit=False, pll=False):
    capacity = 244277248 if case == "large" else 122142720
    timing = 1 if pit or case in gpt.GATED else 2 if case == "hs200" else 3
    top, info = "0602", f"H{timing:02X} T57 R8 L03"
    if case == "drive":
        top, info = "0103", "H31 T17 R7 LFF"
    suffix = f"V{gpt.VARIANT.get(case, 0)} X3" if qualified else "V0 PIO"
    if pll:
        top = "0102" if case == "pll-source" else "0101"
        gates = 2 if case == "pll-gated" else 0
        info = info.replace("L03", "L0A")
        return f"A05P15 {capacity} {info} C{initial:08X} P{top} G{gates} {suffix}"
    return f"A05P14 {capacity} {info} C{initial:08X} P{top} G2 {suffix}"


def check(case, lines, raw, dma, clock, mask, complete, pit, decode_gpt, pll_reads=None):
    _, _, ext, reads, requests, words, config, blocks = raw
    starts = dma[0]
    # Each bit represents exactly one register read. The model rejects
    # duplicates, unrelated accesses and samples taken during a transfer.
    expected = 0
    if reads or case in PLL_PATH + PLL_FIRST:
        expected = 7
    if starts or case in BEFORE + PLL_BEFORE or (case.startswith("dma-") and requests >= 385):
        expected = 63
    if complete or case in AFTER + PLL_AFTER:
        expected = 511
    if mask != expected:
        raise ValueError(f"{case}: snapshot mask {mask} expected {expected}, {raw}, {lines}")
    if pll_reads is not None:
        count = {0: 0, 7: 2, 63: 4, 511: 6}[expected]
        # The top/infra check precedes the PLL reads. A failed path
        # must suppress the two reads of that entire snapshot.
        if case in BEFORE + AFTER + PLL_PATH:
            count -= 2
        if pll_reads != count:
            raise ValueError(f"{case}: {pll_reads} PLL accesses, expected {count}")
    if expected and lines[0] != header(case, clock[0], starts > 417, pit, pll_reads is not None):
        raise ValueError(f"{case}: wrong link telemetry {lines}, {raw}, {dma}")
    if case == "bad-gpt" and decode_gpt(lines)["stop"] != "GPT SIGNATURE":
        raise ValueError("Unexpected GPT signature diagnostic")
    if case in STOP or case in PLL_STOP:
        if case in PLL_PATH + PLL_FIRST:
            wanted = 0, 0, 512
        elif case in HEADER:
            n = 2 if case == "header-second" else 3
            wanted = n, 0, (n + 1) * 512
        else:
            pio = 38 * 512 + 4096 + 17 * 2**20
            replay = 4096 + 33 * 2**20
            wanted = (391, 385, pio) if case in BEFORE + PLL_BEFORE else (2059, 2053, pio + 4 * replay)
        if ((reads, requests, words * 4) != wanted or (ext, config, blocks) != (1, clock[0], 7)
                or not lines[3].endswith("BACK 1") or any("MB/S" in line for line in lines)):
            raise ValueError(f"{case}: wrong last transfer or host state {raw}, expected {wanted}")
        report = decode_gpt(lines)
        if (report["stop"] != STOP.get(case, PLL_STOP.get(case)) or not report["host_restored"] or report["read_metrics"] is not None):
            raise ValueError(f"{case}: invalid failure transcript {lines}")

    # The shared P9/P12 assertions count only the initial header. Preserve
    # the actual counters for the JSON report and the per-snapshot checks.
    counters = list(raw)
    extra = max(0, min(reads, 3) - 1)
    counters[3] -= extra
    counters[5] -= extra * 128
    return counters
