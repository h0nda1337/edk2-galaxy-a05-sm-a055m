"""Correlate a short Android control with Perfetto. Writes only sanitized intervals on the host."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from check_emmc_sample import BUILD, require
from qd1_trace import MODES, sanitize

CONFIG = b"""buffers { size_kb: 4096 fill_policy: DISCARD }
duration_ms: 7500
data_sources { config { name: "linux.ftrace" ftrace_config {
 ftrace_events: "block/block_rq_issue"
 ftrace_events: "block/block_rq_complete"
} } }
"""
# Perfetto uses the trace device number. For mmcblk0 (179,0) this is
# major << 8. Reject any different target instead of searching other disks.
MMC = 179 << 8


def block_events(trace, writes):
    events, phases = [], []
    for packet in trace.packet:
        if packet.HasField("ftrace_stats"):
            stats = packet.ftrace_stats
            phases.append(stats.phase)
            require(not (stats.failed_ftrace_events or stats.unknown_ftrace_events or stats.ftrace_parse_errors
                         or stats.atrace_errors or stats.exclusive_feature_error), "Perfetto source failure")
            for cpu in stats.cpu_stats:
                require(not (cpu.overrun or cpu.commit_overrun or cpu.dropped_events), "Kernel buffer overrun")
        for buf in packet.trace_stats.buffer_stats:
            require(not (buf.chunks_discarded or buf.chunks_overwritten or buf.trace_writer_packet_loss
                         or buf.bytes_overwritten or buf.abi_violations or buf.oversized_packets_dropped),
                    "Lost trace packets")
        f = packet.ftrace_events
        require(not (f.lost_events or f.error or f.ftrace_clock), "Lost events or non-boot clock")
        for ev in f.event:
            name = ev.WhichOneof("event")
            if name not in ("block_rq_issue", "block_rq_complete"):
                continue
            blk = getattr(ev, name)
            if blk.dev != MMC or not blk.rwbs.startswith("W" if writes else "R"):
                continue
            issue = name == "block_rq_issue"
            require(ev.HasField("timestamp") and ev.HasField("pid") and blk.HasField("sector")
                    and blk.HasField("nr_sector"), "Missing event fields")
            if issue:
                require(not blk.HasField("bytes") or blk.bytes == blk.nr_sector * 512,
                        "Inconsistent issue length")
            else:
                require(blk.HasField("error") or blk.HasField("errors"), "Missing completion status")
            error = 0 if issue else blk.error or blk.errors
            events.append((ev.timestamp, ev.pid, issue, blk.sector, blk.nr_sector, error))
    require(phases == [1, 2] and events, "Incomplete Perfetto session")
    return events


def capture(adb, serial, mode, binary, pb):
    phone = [adb, "-s", serial]
    shell = [*phone, "shell", "-T"]

    def query(cmd, timeout=8):
        return subprocess.run([*shell, cmd], check=True, capture_output=True, timeout=timeout).stdout.strip()

    def record():
        # Base64 preserves the protobuf across Windows adb shell newline conversion.
        cmd = "set -o pipefail; perfetto --txt -c - -o - | base64"
        proc = subprocess.run([*shell, cmd], input=CONFIG, capture_output=True, timeout=15, check=True)
        raw = base64.b64decode(b"".join(proc.stdout.split()), validate=True)
        return pb.Trace.FromString(raw)

    require(query("getprop ro.product.model") == b"SM-A055M" and query("getprop ro.build.PDA") == BUILD.encode()
            and query("getprop sys.boot_completed") == b"1" and query("id -u") == b"2000",
            "Expected the selected A05 in One UI and unprivileged shell")
    require(query("awk '$3==\"mmcblk0\" {print $1,$2}' /proc/diskstats") == b"179 0", "Unexpected disk")
    require(mode == "system" or query("stat -f -c %T /data/local/tmp") == b"f2fs", "Expected F2FS")
    require(b"Tracing sessions: 0 (started: 0)" in query("perfetto --query"), "Perfetto is in use")
    require(mode in MODES and binary.is_file() and binary.stat().st_size <= 2**21, "Expected a local helper")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    slot = query("mktemp -d /data/local/tmp/a05-io-XXXXXXXX").decode("ascii")
    require(re.fullmatch(r"/data/local/tmp/a05-io-[A-Za-z0-9]{8}", slot), "Invalid temporary directory")
    exe = slot + "/readctl"
    try:
        subprocess.run([*phone, "push", str(binary.resolve()), exe], capture_output=True, timeout=12, check=True)
        require(query("sha256sum " + exe).split()[0].decode() == digest, "Helper hash mismatch")
        query("chmod 700 " + exe)
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(record)
            for _ in range(12):
                if b"Tracing sessions: 1 (started: 1)" in query("perfetto --query"):
                    break
                time.sleep(.05)
            else:
                raise ValueError("No active Perfetto session")
            arg = "" if mode == "system" else f" --candidate-{mode}-test"
            logs = query("cd " + slot + " && ./readctl" + arg, timeout=18)
            trace = pending.result()
    finally:
        query(f"rm -f {exe} && rmdir {slot} && test ! -e {slot}")
    events = block_events(trace, mode == "write")
    return sanitize(mode, [json.loads(line) for line in logs.splitlines()], events)


def main():
    from perfetto.protos.perfetto.trace import perfetto_trace_pb2 as pb
    from google.protobuf.message import DecodeError

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES,
                        help="system reads factory files. read and write first fill a disposable 256 MiB file.")
    parser.add_argument("--helper", required=True, type=Path, help="Trusted local A05 build with A05_TRACE_CLOCK")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--adb", default="adb")
    args = parser.parse_args()
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial or not args.output.parent.is_dir() or args.output.exists():
        parser.error("Set ANDROID_SERIAL and supply a new result path")
    try:
        rows = capture(args.adb, serial, args.mode, args.helper, pb)
        with args.output.open("x", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
    except (OSError, KeyError, IndexError, TypeError, DecodeError, subprocess.SubprocessError) as exc:
        # No command lines or raw event contents in diagnostics.
        sys.exit(f"Capture or cleanup failed ({type(exc).__name__})")
    except ValueError as exc:
        sys.exit(str(exc))
    print(f"{args.mode}: verified 1200 calls. Saved relative timings only.")


if __name__ == "__main__":
    main()
