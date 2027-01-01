"""Run the miniport's portable C on two isolated AArch64 QEMU card models.

All data is synthetic. No Windows media, disk path, guest agent, network or
administrator privileges are required. Only the two emulator paths are inputs.
"""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from test_windows_msdc import N, ROOT, SRC, fixture

SIZE = N * 512
COMPACT = 1052672 * 512
WRITES = [(2048, 1, 0x81), (534400, 128, 0x82), (567296, 128, 0x83), (50898943, 1, 0x84)]


def check(value, msg):
    if not value:
        raise RuntimeError(msg)


def run(folder, *cmd):
    subprocess.run(cmd, cwd=folder, check=True, stdout=subprocess.DEVNULL)


def build(folder, cow, *, timing=False):
    out = folder / ("overlay.elf" if cow else "readonly.elf")
    flags = ["-DA05_LAB_COW=1"] if cow else []
    if timing:
        check(cow, "Timing diagnostics require the overlay model")
        flags += ["-DA05_LAB_TIMING=1", "-DA05_TIMER_GUEST=1"]
        out = folder / "timer.elf"
    run(folder, "aarch64-linux-gnu-gcc", "-std=c17", "-O2", "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-nostdlib", "-static", "-no-pie", "-mcpu=cortex-a55",
        "-mstrict-align", "-mgeneral-regs-only", "-fno-stack-protector", "-I", SRC, *flags,
        "-Wl,-Ttext=0x40200000,-e,_start,--build-id=none", ROOT / "tests/A05WindowsGuest.c",
        SRC / "Msdc.c", SRC / "Scsi.c", "-o", out)
    return out


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare(folder, case, cow):
    edges = fixture(case, cow)
    if case == "backup":
        edges[34 * 512 + 23] ^= 1
    if case == "mbr":
        edges[511] = 0
    if case == "other":
        edges = fixture(overlay=not cow)
    pieces = [(0, edges[:34 * 512]), (128, b"\xa5" * 65536), (567296, b"\x3c" * 1024),
              ((N if cow else COMPACT // 512) - 33, edges[34 * 512:])]
    if not cow:
        base = folder / "winpe-lab.bin"
        with base.open("xb") as f:
            f.truncate(COMPACT)
            for sector, payload in pieces:
                f.seek(sector * 512)
                f.write(payload)
        return base

    base = folder / "base.qcow2"
    run(folder, "qemu-img", "create", "-q", "-f", "qcow2", base, str(SIZE))
    for sector, payload in pieces:
        (folder / "piece").write_bytes(payload)
        run(folder, "qemu-io", "-f", "qcow2", "-c",
            f"write -qs piece {sector * 512} {len(payload)}", base)
    for child in ("test-cow.qcow2", "expected.qcow2"):
        run(folder, "qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base, child)
    return base


def check_overlay(folder, good):
    if good:
        for sector, count, pattern in WRITES:
            run(folder, "qemu-io", "-f", "qcow2", "-c",
                f"write -qP {pattern} {sector * 512} {count * 512}", "expected.qcow2")
    for file in ("base.qcow2", "test-cow.qcow2", "expected.qcow2"):
        run(folder, "qemu-img", "check", "-q", "-f", "qcow2", file)
    run(folder, "qemu-img", "compare", "-q", "-f", "qcow2", "-F", "qcow2",
        "test-cow.qcow2", "expected.qcow2")


def execute(folder, emulator, elf, base, cow, case, expected, *, timer=0):
    env = {k: v for k, v in os.environ.items() if not k.startswith("A05_")}
    extra = []
    if cow:
        disk = folder / "test-cow.qcow2"
        env.update(A05_VIRTUAL_PIO="os-overlay", A05_LAB_DISK=str(disk), A05_LAB_BACKING=str(base))
        extra = ["-drive", "id=labcard,if=none,format=qcow2,file=test-cow.qcow2"]
    else:
        env["A05_VIRTUAL_PIO"] = "postcrc" if case == "crc" else "read"
    check(not timer or (cow and case == "good" and not expected), "Only inject after a valid handoff")
    (folder / "expect").write_bytes(struct.pack("<II", expected, timer))
    (folder / "guest.elf").write_bytes(elf.read_bytes())
    cmd = [emulator, "-machine", "virt,gic-version=3,its=off", "-accel", "tcg",
           "-cpu", "cortex-a55,cntfrq=13000000", "-smp", "1", "-m", "128", "-nodefaults",
           "-display", "none", "-nic", "none", "-no-reboot", "-monitor", "none",
           "-serial", "file:uart", "-qmp", "stdio", *extra,
           "-device", "loader,file=expect,addr=0x46000000,force-raw=on",
           "-device", "loader,file=guest.elf,cpu-num=0"]
    uart = folder / "uart"
    with (folder / "trace").open("wb") as trace, subprocess.Popen(
            cmd, env=env, cwd=folder, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=trace) as proc:
        try:
            deadline = time.monotonic() + 15
            while proc.poll() is None and time.monotonic() < deadline:
                if uart.exists() and b"\n" in uart.read_bytes():
                    proc.communicate(b'{"execute":"qmp_capabilities"}\n{"execute":"quit"}\n',
                                     timeout=5)
                    break
                time.sleep(0.01)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    log = (folder / "trace").read_text()
    result = uart.read_text().strip() if uart.exists() else ""
    check(proc.returncode == 0 and result == "PASS 0000", f"{case} {result}\n{log[-1600:]}")
    check("Virtual card rejected" not in log and f"event={0x03000000 | expected:08x}" in log, log)
    if cow:
        check("event=45425331 cmd=3 rd=1536 writes=0 wr=0 flush=0 ntfs=2 errors=0" in log, log)
        if timer:
            check("event=03000000 cmd=6 rd=34304 writes=0 wr=0 flush=0 ntfs=0 errors=0" in log, log)
            return log
        final = "event=54455354 cmd=17 rd=237056 writes=4 wr=132096 flush=5 ntfs=131 errors=0"
        if expected:
            check("writes=0 wr=0 flush=0" in log.splitlines()[-1], log)
    else:
        check("LAB EBS cmd=3 rd=1 multi=1 bytes=1536 bad=0" in log, log)
        final = "event=54455354 cmd=9 rd=3 multi=5 bytes=104960 bad=0"
        if case == "crc":
            check(f"Injected lab data CRC at {N - 1}" in log, log)
    if expected:
        check("event=54455354" not in log, log)
    else:
        check(final in log, log)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--readonly", required=True, type=Path)
    p.add_argument("--overlay", required=True, type=Path)
    args = p.parse_args()
    cases = {"good": 0, "mbr": 9, "guid": 10, "backup": 11, "array-crc": 11,
             "extra": 12, "other": 12}
    with tempfile.TemporaryDirectory(prefix="a05-handoff-") as name:
        root = Path(name).resolve()
        for cow, emulator in ((False, args.readonly), (True, args.overlay)):
            model = "overlay" if cow else "readonly"
            elf = build(root, cow)
            special = {"disk": 12, "msr": 12, "ntfs": 12, "attributes": 12} if cow else {"crc": 4}
            for case, expected in {**cases, **special}.items():
                folder = root / f"{model}-{case}"
                folder.mkdir(mode=0o700)
                base = prepare(folder, case, cow)
                before = sha(base)
                execute(folder, emulator.resolve(strict=True), elf, base, cow, case, expected)
                if cow:
                    check_overlay(folder, expected == 0)
                check(sha(base) == before, f"Base changed in {folder.name}")
                print(f"{folder.name} PASS error={expected}", flush=True)


if __name__ == "__main__":
    main()
