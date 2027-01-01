"""Validate one QEMU MSDC/Windows handoff and emit only public counters.

Input is a private experiment directory. Paths, device identifiers, screen
contents, OS data and diagnostic memory are never copied to the report.
"""
import argparse
import json
from pathlib import Path
import re

SIZE = 122142720 * 512
EBS = 0x45425331
LAB_EVENT = re.compile(r"LAB (EBS|Windows event=([0-9a-f]{8})) cmd=(\d+) rd=(\d+) "
                       r"multi=(\d+) bytes=(\d+) bad=(\d+)$")
COW_EVENT = re.compile(r"COW event=([0-9a-f]{8}) cmd=(\d+) rd=(\d+) writes=(\d+) "
                       r"wr=(\d+) flush=(\d+) ntfs=(\d+) errors=(\d+)$")
FIELDS = ("commands", "single_reads", "multi_reads", "read_bytes", "errors")
COW_FIELDS = ("commands", "read_bytes", "writes", "write_bytes", "flushes", "ntfs_sectors", "errors")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def valid_counters(row, fields):
    require(set(row) == set(fields) and all(type(x) is int and x >= 0 for x in row.values()),
            "Malformed counter")
    require(row["errors"] == 0, "Device rejected an operation")
    require(row["read_bytes"] % 512 == 0, "Unaligned read count")
    if "ntfs_sectors" in row:
        require(row["ntfs_sectors"] * 512 <= row["read_bytes"], "NTFS sectors exceed reads")
    if "write_bytes" in row:
        require(row["write_bytes"] % 512 == 0 and
                row["writes"] * 512 <= row["write_bytes"] <= row["writes"] * 65536,
                "Invalid write length")
        reads = row["commands"] - row["writes"] - 1
        if row["commands"]:
            require(0 <= reads * 512 <= row["read_bytes"] <= reads * 65536, "Invalid read length")


def count_reads(row, limit=128):
    singles, multi = row["single_reads"], row["multi_reads"]
    require(row["commands"] == 1 + singles + multi and
            singles + 2 * multi <= row["read_bytes"] // 512 <= singles + limit * multi,
            "Read totals disagree with CMD8/17/18")


def owned_clusters(row):
    require(isinstance(row, dict) and set(row) == {"esp_bytes", "ntfs_bytes", "other_bytes"} and
            all(type(n) is int and n % 65536 == 0 for n in row.values()) and
            row["other_bytes"] == 0 and 0 < row["ntfs_bytes"] <= 24 * 2**30 and
            0 < row["esp_bytes"] <= 260 * 2**20, "Unexpected QCOW2 cluster coverage")
    return row


def summarize_audit(a):
    """Preserve the counter-only schema, including for earlier closed-disk reports."""
    required = {"virtual_bytes", "gpt_primary_and_backup", "ntfs_backup", "sentinel_offsets",
                "sentinel_bytes_each", "gap", "cluster_integrity", "sourced_from_active_overlay",
                "equal_to_base", "cow_sha256", "prep_sha256"}
    extra = {"base_sha256", "sourced_from_preparation"}
    require(isinstance(a, dict) and set(a) in (required, required | extra), "Unknown audit format")
    expected = dict(offset=50898944*512, bytes=34786*2**20, mib=34786, boundary_clusters=2,
                    guaranteed_zero_between_clusters=34786*2**20 - 131072)
    require(type(a["virtual_bytes"]) is int and a["virtual_bytes"] == SIZE and
            a["cluster_integrity"] is True and a["gpt_primary_and_backup"] is True and
            a["ntfs_backup"] is True and a["gap"] == expected and
            all(type(v) is int for v in a["gap"].values()) and
            type(a["sentinel_bytes_each"]) is int and a["sentinel_bytes_each"] == 4096 and
            a["sentinel_offsets"] == [50898944*512, SIZE-2**20-4096] and
            all(type(v) is int for v in a["sentinel_offsets"]), "Invalid disk guards")
    equal = a["equal_to_base"]
    require(isinstance(equal, dict) and set(equal) == {"primary_mib", "secondary_mib", "msr"} and
            all(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)
                for s in [*equal.values(), *[a[k] for k in a if k.endswith("_sha256")]]),
            "Invalid SHA-256 field")
    if "sourced_from_preparation" in a:
        owned_clusters(a["sourced_from_preparation"])
    return dict(unchanged_gpt_msr=True, ntfs_backup=True, gap_mib=expected["mib"],
                **owned_clusters(a["sourced_from_active_overlay"]))


def validate_dma(dma, row):
    require(isinstance(dma, dict) and set(dma) == {"starts", "dual", "bytes", "phase"}
            and all(type(v) is int and v >= 0 for v in dma.values()) and dma["phase"] == 0,
            "Invalid DMA counter or unfinished transaction")
    require(6 + dma["starts"] + row["writes"] == row["commands"] and
            67 * 512 + dma["bytes"] == row["read_bytes"],
            "DMA counters do not cover all post-discovery reads")
    dma_delta(dma["starts"], dma["dual"], dma["bytes"])


def dma_delta(count, dual, n):
    # The model uses a second BD exactly when the payload exceeds 32 KiB.
    require(0 <= dual <= count and n % 512 == 0 and
            (count - dual) * 512 + dual * 33280 <= n <= (count + dual) * 32768,
            "Invalid DMA segment totals")


def dma_summary(trace, events):
    pattern = re.compile(r"READDMA event=([0-9a-f]{8}) starts=(\d+) dual=(\d+) bytes=(\d+) phase=(\d+)$")
    lines = [line for line in trace.splitlines() if "READDMA" in line or "COW event=" in line]
    require(len(lines) == 2 * len(events), "Missing DMA or COW samples")
    prev = dict(starts=0, dual=0, bytes=0, phase=0)
    for i, (tag, row) in enumerate(events):
        m = pattern.search(lines[2*i])
        require(m and int(m[1], 16) == tag and COW_EVENT.search(lines[2*i+1]),
                "Unpaired DMA event")
        dma = dict(zip(prev, map(int, m.groups()[1:]), strict=True))
        if i <= 3:
            require(not any(dma.values()), "DMA before GPT verification")
        else:
            validate_dma(dma, row)
            dma_delta(*(dma[k]-prev[k] for k in ("starts", "dual", "bytes")))
        prev = dma
    require(prev["starts"] > 0, "Missing DMA reads")
    return prev


def verify_dma_idle(registers, idle):
    """Require the same paused frame and the cleared read engine, with no guest addresses."""
    expected = dict(tag=0x41305744, commands=idle["commands"], cfg=0x0220019B,
                    irq=0, fifo=0, desc=0, control=0, status=0)
    require(isinstance(registers, dict) and registers == expected
            and all(type(x) is int for x in registers.values()), "Invalid DMA idle snapshot")


def validate(report):
    allowed = {"model", "open_error", "open", "last_logged", "bcd_bytes", "uefi", "idle", "timer_stop", "audit", "read_dma", "dma_idle"}
    require(set(report) <= allowed and type(report["open_error"]) is int, "Unexpected fields")
    cow = report["model"] == "LABM0002"
    require(cow or report["model"] == "LABM0001", "Unknown ACPI device")
    ebs = report["uefi"]
    valid_counters(ebs, FIELDS + (("ntfs_sectors",) if cow else ()))
    count_reads(ebs, 128 if cow else 2048)
    require(ebs["multi_reads"] and report["bcd_bytes"] in (16384, 24576), "Incomplete UEFI trace")
    if cow:
        require(ebs["ntfs_sectors"] > 0, "Missing boot reads from NTFS")
    fields = COW_FIELDS if cow else FIELDS
    init, last = report["open"], report["last_logged"]
    valid_counters(init, fields)
    valid_counters(last, fields)
    require(all(last[k] >= init[k] for k in fields), "Final counters went backwards")
    require(not ({"timer_stop", "idle", "audit", "read_dma", "dma_idle"} & set(report)) or cow, "Unexpected overlay details")
    if report["open_error"]:
        # The failing CMD17 is counted on issue but never transferred a sector.
        require(not cow and report["open_error"] == 4 and
                init == dict(zip(FIELDS, [3, 3, 0, 1024, 0])) and init == last and
                "idle" not in report, "Unexpected post-EBS CRC behavior")
        return
    require(init["commands"] == 6 and init["read_bytes"] == 67 * 512,
            "Missing identity / PMBR / GPT reads")
    if not cow:
        count_reads(init)
        count_reads(last)
        require(init["single_reads"] == 3 and last["read_bytes"] >= 67 * 512 + 640 * 1024,
                "Incomplete read probe")
        require("idle" not in report, "Unexpected read-only idle counters")
        return
    require(not (init["writes"] or init["flushes"] or init["ntfs_sectors"]),
            "Storage traffic before identity check")
    require(last["flushes"] > 0 and last["writes"] > 0 and last["ntfs_sectors"] > 0,
            "Missing Windows read/write or flush")
    if "read_dma" in report:
        require("timer_stop" not in report and last["read_bytes"] > 67 * 512,
                "Missing completed DMA transfer")
        validate_dma(report["read_dma"], last)
    if "timer_stop" in report:
        stop = report["timer_stop"]
        require("idle" not in report and stop["event"] == "042a8405" and
                stop["block_count"] == 8 and stop["fifo"] == 0 and stop["irq"] == 0x1108 and
                type(stop["events"]) is int and stop["events"] > 1, "Missing terminal timer fault")
        frozen = stop["snapshot"]
        valid_counters(frozen, FIELDS + ("writes", "ntfs_sectors", "ntfs_requests", "irq"))
        count_reads({**frozen, "commands": frozen["commands"] - frozen["writes"]})
        require(all(frozen[key] == last[key] for key in frozen.keys() & last.keys())
                and frozen["irq"] == stop["irq"] and 0 < frozen["ntfs_requests"] <= frozen["ntfs_sectors"],
                "The adapter did not stop at the first error")
    if "idle" in report:
        idle = report["idle"]
        valid_counters(idle, FIELDS + ("writes", "ntfs_sectors", "ntfs_requests", "irq"))
        require(not idle["irq"] and idle["writes"] >= last["writes"] and
                idle["commands"] >= last["commands"] and idle["read_bytes"] >= last["read_bytes"]
                and idle["ntfs_sectors"] >= last["ntfs_sectors"] and
                0 < idle["ntfs_requests"] <= idle["ntfs_sectors"] <= 128 * idle["ntfs_requests"]
                and idle["ntfs_requests"] <= idle["single_reads"] + idle["multi_reads"],
                "Idle counters inconsistent with trace")
        count_reads({**idle, "commands": idle["commands"] - idle["writes"]})
        delta = idle["commands"] - last["commands"] - idle["writes"] + last["writes"]
        require(delta*512 <= idle["read_bytes"] - last["read_bytes"] <= delta*65536 < 2**32,
                "Inconsistent read delta")
    require(("dma_idle" in report) == ("read_dma" in report and "idle" in report),
            "Missing matching DMA or idle counters")
    if "dma_idle" in report:
        verify_dma_idle(report["dma_idle"], report["idle"])
    if "audit" in report:
        a = report["audit"]
        keys = {"esp_bytes", "ntfs_bytes", "other_bytes"}
        require(isinstance(a, dict) and set(a) == keys | {"unchanged_gpt_msr", "ntfs_backup", "gap_mib"}
                and a["unchanged_gpt_msr"] is True and a["ntfs_backup"] is True and
                type(a["gap_mib"]) is int and a["gap_mib"] == 34786, "Overlay audit mismatch")
        owned_clusters({key: a[key] for key in keys})


def check_launch(argv, cow):
    """Audit the recorded invocation. Never execute it or open its drive."""
    require(isinstance(argv, list) and all(type(x) is str and x for x in argv), "Malformed launch")
    flags = ["-machine", "-nic", "-cpu", "-m", "-display", "-serial", "-dtb", "-monitor", "-qmp",
             *(["-device"]*5), "-bios", "-no-shutdown", "-no-reboot", "-smp"]
    if cow:
        flags.append("-drive")
    want = 1 + 2*len(flags) - 2
    require(len(argv) == want and [s for s in argv if s.startswith("-")] == flags,
            "Unexpected launch arguments or extra devices")

    def value(flag):
        return argv[argv.index(flag) + 1]
    require(value("-nic") == "none" and value("-m") == "4096" and
            value("-cpu") == "cortex-a55,cntfrq=13000000" and
            value("-smp") == "8,cores=8,sockets=1,threads=1" and
            value("-machine") == "virt,gic-version=3,virtualization=on,acpi=off,its=off" and
            value("-display") == value("-monitor") == "none", "Unexpected virtual board")
    require(not any(re.search(r"nvme|usb-|scsi-|virtio-blk|/dev/|vfio", a) for a in argv),
            "Alternate storage or passthrough")
    devices = [argv[i + 1] for i, v in enumerate(argv) if v == "-device"]
    firmware = value("-bios")
    require(firmware.startswith("/") and firmware.endswith("/os.fd" if cow else "/read.fd") and
            devices[0] == f"loader,file={firmware},addr=0x40080000,force-raw=on" and
            re.fullmatch(r"loader,file=/[^,]+/lk-board\.dtb,addr=0x4bc80000,force-raw=on", devices[1]) and
            re.fullmatch(r"loader,file=/[^,]+/entry\.bin,addr=0x40800000,force-raw=on,cpu-num=0", devices[2]) and
            devices[3:] == [f"loader,addr={s},data=0x13579bdf,data-len=4"
                            for s in ("0x75e4fffc", "0x762ce000")], "Unexpected loader or marker")
    if cow:
        require(re.fullmatch(r"id=labcard,if=none,file=/[^,]+/test-cow\.qcow2,format=qcow2",
                             value("-drive")), "Expected one virtual lab overlay")


def snapshot_counters(raw, last):
    # The model exposes only the low 32 bits at 0xec. Recover a unique total
    # from the full trace and the maximum possible unlogged read volume.
    result = dict(zip(FIELDS + ("writes", "ntfs_sectors", "ntfs_requests", "irq"),
                      (raw[k] for k in ("cmd", "CMD17", "CMD18", "read_bytes_mod32", "errors",
                                        "CMD24_25", "ntfs_sectors", "ntfs_requests", "irq")), strict=True))
    require(all(type(v) is int and 0 <= v < 2**32 for v in result.values()), "Invalid register")
    reads = result["commands"] - last["commands"] - (result["writes"] - last["writes"])
    diff = (result["read_bytes"] - last["read_bytes"]) % 2**32
    require(reads*512 <= diff <= reads*65536 < 2**32, "Invalid or ambiguous read delta")
    result["read_bytes"] = last["read_bytes"] + diff
    return result


def collect(folder, *, expect_timeout=False, expect_dma=False):
    uart = (folder / "uart.log").read_text(errors="replace")
    trace = (folder / "error.log").read_text(errors="replace")
    require(uart.count("A05 LAB EXIT BOOT SERVICES") == 1 and
            uart.count("A05 LAB RAM guard Success") == 1 and "Virtual card rejected" not in trace,
            "Missing handoff or transport fault")
    model, = re.findall(r"no PCI, (LABM000[12])", uart)
    cow = model == "LABM0002"
    argv = json.loads((folder / "args.json").read_text())
    check_launch(argv, cow)
    has_dma = "READDMA" in trace
    if expect_dma or Path(argv[0]).name == "qemu-a05-dma":
        require(has_dma, "Missing read DMA trace")
    require(not has_dma or (cow and not expect_timeout), "Wrong read DMA model")
    bcd, = re.findall(r"\\Boot\\BCD (\d+)", uart)
    hex_line, = re.findall(r"PIO HEX TOTAL CMD17 CMD18 BYTES REJECTS(?: NTFS-SECTORS)? ([0-9A-F ]+)", uart)
    keys = FIELDS + (("ntfs_sectors",) if cow else ())
    ebs = dict(zip(keys, [int(v, 16) for v in hex_line.split()], strict=True))
    all_events = []
    fields = COW_FIELDS if cow else FIELDS
    for line in trace.splitlines():
        m = (COW_EVENT if cow else LAB_EVENT).search(line)
        if not m:
            require(not any(k in line for k in ("LAB EBS ", "LAB Windows event=", "COW event=")),
                    "Incomplete or mixed model trace")
            continue
        event = int(m[1] if cow else m[2] or "45425331", 16)
        row = dict(zip(fields, map(int, m.groups()[1 if cow else 2:]), strict=True))
        valid_counters(row, fields)
        if len(all_events) > 1:
            require(all(row[k] >= all_events[-1][1][k] for k in fields), "Counters decreased")
        all_events.append((event, row))
    require(len(all_events) >= 5 and [x[0] for x in all_events[:3]] == [EBS, 0x1000000, 0x2000000]
            and not any(all_events[1][1].values()) and not any(all_events[2][1].values()),
            "Missing EBS or fresh Windows adapter")
    first = all_events[0][1]
    require(all(first[k] == ebs[k] for k in first.keys() & ebs.keys()), "UART / model mismatch")
    if cow:
        require(first["writes"] == first["flushes"] == 0 and
                "A05 LAB two external markers intact" in uart, "UEFI guard failure")
    negative = "Injected lab data CRC at 122142719" in trace
    error = 4 if negative else 0
    require(all_events[3][0] == (0x03000000 | error), "Unexpected open status")
    terminal = []
    if expect_timeout:
        require(cow and not negative, "Timer stop needs the overlay profile")
    for tag, row in all_events[4:]:
        if expect_timeout and (terminal or tag == 0x042a8405):
            require(tag in (0x04288405, 0x042a8405) and (not terminal or row == terminal[0]),
                    "Traffic continued after the timer fault")
            terminal.append(row)
            continue
        require((tag >> 24 == 4 and (tag & 255) == error) or
                (cow and tag in (0x57000018, 0x57000019, 0x464c5331)), "Unexpected driver event")
    report = dict(model=model, bcd_bytes=int(bcd), uefi=ebs, open=all_events[3][1],
                  open_error=error, last_logged=all_events[-1][1])
    if has_dma:
        report["read_dma"] = dma_summary(trace, all_events)
    if expect_timeout:
        require(len(terminal) > 1 and not (folder / "counters.json").exists(), "Missing timer stop")
        raw = json.loads((folder / "timeout.json").read_text())
        report["timer_stop"] = dict(event="042a8405", events=len(terminal), block_count=raw["block_count"],
                                    fifo=raw["fifo"], irq=raw["irq"],
                                    snapshot=snapshot_counters(raw, report["last_logged"]))
    elif cow and (folder / "counters.json").exists():
        raw = json.loads((folder / "counters.json").read_text())
        report["idle"] = snapshot_counters(raw, report["last_logged"])
    idle_path = folder / "dma-idle.json"
    if idle_path.exists():
        report["dma_idle"] = json.loads(idle_path.read_text())
    if cow and (folder / "audit.json").exists():
        a = json.loads((folder / "audit.json").read_text())
        report["audit"] = summarize_audit(a)
    validate(report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expect-write-timeout", action="store_true",
                        help="Only accept the separate negative overlay run with latched A05_TIMER")
    parser.add_argument("--expect-read-dma", action="store_true",
                        help="Require matching DMA and overlay counters at every sample")
    args = parser.parse_args()
    print(json.dumps(collect(args.folder, expect_timeout=args.expect_write_timeout,
                             expect_dma=args.expect_read_dma), indent=2))
