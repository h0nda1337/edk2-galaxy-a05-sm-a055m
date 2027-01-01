"""Run real ExitBootServices with test firmware and a disposable FAT disk.

No Windows files, user disks or block devices. An ARM64 test application
occupies the loader slot. All the other files on the ESP are zero-filled.
"""

import argparse
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import time

from run_windows_handoff import COMPACT, SIZE, ROOT, SRC, N, fixture, sha, check, run

sys.path.insert(0, str(ROOT / "tools"))
from check_windows_board import audit  # noqa: E402
from check_phone_linux import (
    FIXTURES,
    HARNESS,
    make_fixture,
    make_console,
    model_tree,
    put,
    read,
    write_entry,
)  # noqa: E402

MACHINE = "virt,gic-version=3,virtualization=on,acpi=off,its=off"
COMMON = [
    "-cpu",
    "cortex-a55,cntfrq=13000000",
    "-m",
    "4096",
    "-smp",
    "8,cores=8,sockets=1,threads=1",
    "-nic",
    "none",
    "-display",
    "none",
    "-monitor",
    "none",
    "-no-reboot",
]
LOADER = "EFI/Microsoft/Boot/bootmgfw.efi"
FALLBACK = "EFI/BOOT/BOOTAA64.EFI"
BCD = "EFI/Microsoft/Boot/BCD"


def build(folder, inc, cow, dma=None):
    parts = [ROOT / "tests/WindowsBoardGuest.c", SRC / "Msdc.c", SRC / "Scsi.c"]
    options = ["-DA05_LAB_COW"] if cow else []
    if dma is not None:
        check(cow and type(dma) is int and 0 <= dma <= 5, "Invalid virtual DMA case")
        options += ["-DA05_LAB_TIMING", "-DA05_LAB_DMA", f"-DA05_DMA_FAULT={dma}"]
    run(
        folder,
        "clang-19",
        "--target=aarch64-pc-windows-msvc",
        "-ffreestanding",
        "-fno-builtin",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-Wno-unused-function",
        "-Oz",
        "-DA05_SYNTHETIC_VM",
        *options,
        "-I",
        SRC,
        "-isystem",
        inc,
        "-isystem",
        inc / "AArch64",
        "-fuse-ld=lld",
        "-nostdlib",
        *parts,
        "-o",
        "test.efi",
        "-Wl,/entry:EfiMain,/subsystem:efi_application,/nodefaultlib,/timestamp:0,/machine:arm64",
    )
    data = (folder / "test.efi").read_bytes()
    pe = struct.unpack_from("<I", data, 60)[0]
    check(
        data[:2] == b"MZ"
        and data[pe : pe + 6] == b"PE\0\0\x64\xaa"
        and struct.unpack_from("<H", data, pe + 24 + 68)[0] == 10,
        "Expected an ARM64 EFI application",
    )


def medium(folder, cow, env):
    # Only writes files inside a newly created temporary directory.
    raw = folder / "winpe-lab.bin"
    sectors = 532480 if cow else 1048576
    edges = fixture(overlay=cow)
    with raw.open("xb") as image:
        image.truncate((2048 + sectors) * 512 if cow else COMPACT)
        image.seek(0)
        image.write(edges[: 34 * 512])
        image.seek(128 * 512)
        image.write(bytes((13 * i + 17) & 255 for i in range(65536)))
        if not cow:
            image.seek(COMPACT - 33 * 512)
            image.write(edges[34 * 512 :])

    def fat(command, *args):
        sp.run([command, "-i", "winpe-lab.bin@@1048576", *args], cwd=folder, env=env, check=True)

    fat("mformat", "-F", "-T", str(sectors), "-H", "2048", "-N", "0x20270101", "::")
    for d in ("EFI", "EFI/Microsoft", "EFI/Microsoft/Boot", "EFI/BOOT", "Boot", "sources"):
        fat("mmd", "::/" + d)
    slots = (
        {LOADER: 2647480, BCD: 16384}
        if cow
        else {FALLBACK: 3120648, BCD: 16384, "Boot/boot.sdi": 3170304, "sources/boot.wim": 330265241}
    )
    for name, size in slots.items():
        # Only our own child has executable content. Match the lab size gates.
        src = "test.efi" if name in (LOADER, FALLBACK) else "placeholder"
        with (folder / src).open("r+b" if src == "test.efi" else "wb") as f:
            f.truncate(size)
        fat("mcopy", src, "::/" + name)
    if not cow:
        return raw
    base = folder / "base.qcow2"
    run(folder, "qemu-img", "convert", "-f", "raw", "-O", "qcow2", raw, base)
    run(folder, "qemu-img", "resize", "-q", "-f", "qcow2", base, str(SIZE))
    # Only a synthetic VBR, not a formatted NTFS filesystem.
    vbr = bytearray(512)
    vbr[3:14] = b"NTFS    \0\x02\x08"
    struct.pack_into("<Q", vbr, 40, 50331647)
    vbr[510:] = b"\x55\xaa"
    for sector, payload in [
        (567296, vbr),
        (50898944, b"\xa5" * 512),
        (122140664, b"\x5a" * 512),
        (N - 33, edges[34 * 512 :]),
    ]:
        (folder / "piece").write_bytes(payload)
        run(
            folder,
            "qemu-io",
            "-f",
            "qcow2",
            "-c",
            f"write -qs piece {sector * 512} {len(payload)}",
            base,
        )
    for child in ("test-cow.qcow2", "expected.qcow2"):
        run(folder, "qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base, child)
    (folder / "expected.bin").write_bytes(bytes((29 * i + 23) & 255 for i in range(65536)))
    run(
        folder,
        "qemu-io",
        "-f",
        "qcow2",
        "-c",
        f"write -qs expected.bin {601088 * 512} 65536",
        "expected.qcow2",
    )
    return base


def trees(folder, emulator, env):
    sp.run(
        [emulator, *COMMON, "-machine", MACHINE + ",dumpdtb=model.dtb"],
        cwd=folder,
        env=env,
        check=True,
        stderr=sp.PIPE,
    )
    tree = folder / "model.dtb"
    check(
        read(tree, "/intc@c000000", "reg") == "0 c000000 0 40000 0 c040000 0 200000".split(),
        "Unexpected GIC windows",
    )
    check(read(tree, "/psci", "method", "s") == ["smc"], "PSCI mismatch")
    check(
        [int(read(tree, f"/cpus/cpu@{i}", "reg")[0], 16) for i in range(8)]
        == [i << 8 for i in range(8)],
        "Use the QEMU build with the A05 CPU topology",
    )
    base = folder / "base.dtb"
    run(folder, "dtc", "-q", "-I", "dts", "-O", "dtb", "-o", base, FIXTURES / "a05m-base.dts")
    lk = folder / "lk-board.dtb"
    make_fixture(base, lk)
    put(lk, "/serial@11002000", "status", "disabled", kind="s")
    make_console(lk, "padded")
    put(lk, HARNESS, "a05,win-board-check-lab")
    model_tree(folder, None, lk)
    write_entry(folder / "entry.bin")


def launch(folder, emulator, env, mode, dma=None):
    cow = mode in ("overlay", "marker")
    crc = mode == "postcrc"
    opts = []
    local = env.copy()
    if dma is not None:
        check(mode == "overlay" and type(dma) is int and 0 <= dma <= 5, "Invalid DMA mode")
        local["A05_VIRTUAL_READDMA"] = str(dma)
    if cow:
        layer = "negative/test-cow.qcow2" if mode == "marker" else "test-cow.qcow2"
        local.update(
            A05_VIRTUAL_PIO="os-overlay",
            A05_LAB_DISK=str(folder / layer),
            A05_LAB_BACKING=str(folder / "base.qcow2"),
        )
        opts = ["-drive", f"id=labcard,if=none,file={layer},format=qcow2"]
    else:
        local["A05_VIRTUAL_PIO"] = mode
    uart = folder / (mode + ".log")
    trace = uart.with_suffix(".trace")
    cmd = [
        emulator,
        *COMMON,
        "-machine",
        MACHINE,
        "-dtb",
        "virt.dtb",
        "-no-shutdown",
        "-bios",
        "board.fd",
        "-device",
        "loader,file=board.fd,addr=0x40080000,force-raw=on",
        "-device",
        "loader,file=lk-board.dtb,addr=0x4bc80000,force-raw=on",
        "-device",
        "loader,file=entry.bin,addr=0x40800000,force-raw=on,cpu-num=0",
        "-device",
        "loader,addr=0x75e4fffc,data=0x13579bdf,data-len=4",
        "-device",
        "loader,addr=0x762ce000,data=0x13579bdf,data-len=4",
        "-serial",
        "file:" + uart.name,
        "-qmp",
        "stdio",
        *opts,
    ]
    with (
        trace.open("wb") as err,
        sp.Popen(cmd, cwd=folder, env=local, stdin=sp.PIPE, stderr=err, stdout=sp.DEVNULL) as proc,
    ):
        try:
            end = time.monotonic() + 40
            while proc.poll() is None and time.monotonic() < end:
                if uart.exists():
                    data = uart.read_bytes()
                    if (
                        b"SYNTHETIC PASS\n" in data
                        or b"SYNTHETIC FAIL " in data
                        or b"A05 LAB returned" in data
                    ):
                        proc.communicate(
                            b'{"execute":"qmp_capabilities"}\n{"execute":"quit"}\n', timeout=5
                        )
                        break
                time.sleep(0.025)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    log = trace.read_text()
    output = uart.read_text(errors="replace") if uart.exists() else ""
    if mode in ("crc", "marker"):
        detail = "A05 LAB NTFS at 567296" if cow else "A05 LAB read-only PIO"
        check(
            proc.returncode == 0
            and "A05 LAB returned" in output
            and (detail + " Volume Corrupt") in output
            and not any(
                token in output
                for token in (
                    "A05 LAB StartImage",
                    "A05 LAB EXIT BOOT SERVICES",
                    "SYNTHETIC",
                    "A05 LAB GPT EFI System Partition",
                    "A05 LAB two external markers intact",
                )
            ),
            output[-1400:] + "\n" + log[-500:],
        )
        check("event=" not in log and "LAB EBS" not in log and "Virtual card rejected" not in log, log)
        if not cow:
            check(f"Injected lab data CRC at {N - 1}" in log, log)
        print("PASS", mode, "UEFI STOP", detail, flush=True)
        return
    check(
        proc.returncode == 0 and "SYNTHETIC PASS" in output and "FAIL" not in output,
        mode + " failed\n" + output[-1600:] + "\n" + log[-800:],
    )
    specific = "OVERLAY READBACK" if cow else "CRC STOP" if crc else "WRITE PROTECTED"
    if dma:
        specific = "DMA STOP"
    tokens = [
        "A05 LAB read-only PIO Success",
        "A05 LAB CNTFRQ 13000000 Hz",
        "LABM0002" if cow else "LABM0001",
        "A05 LAB ACPI PSCI SMC",
        "A05 LAB ACPI vCPUs 8",
        "A05 LAB ACPI table count 3 checked mask 7",
        "A05 LAB device 122142720 blocks of 512",
    ]
    if cow:
        tokens += ["A05 LAB two external markers intact", "A05 LAB NTFS at 567296 Success"]
    tokens += [
        "A05 LAB GPT EFI System Partition",
        "A05 LAB LoadImage Success",
        "A05 LAB RAM guard Success",
        "SYNTHETIC EFI OWNER REFUSED",
        "A05 LAB PIO HEX TOTAL",
        "A05 LAB EXIT BOOT SERVICES",
        "SYNTHETIC " + specific,
        "SYNTHETIC PASS",
    ]
    pos = 0
    for token in tokens:
        check(output.count(token) == 1 and output.find(token, pos) >= 0, token + "\n" + output[-1400:])
        pos = output.index(token, pos) + len(token)
    check("Virtual card rejected" not in log, log)
    # Match the independent QEMU endpoint to the self-reported firmware totals.
    [row] = [s for s in output.splitlines() if "A05 LAB PIO HEX TOTAL" in s]
    n, one, multi, size, bad, *ntfs = [int(x, 16) for x in row.split()[-(6 if cow else 5) :]]
    check(not bad and n == one + multi + 1 and one and multi and size % 512 == 0, row)
    if cow:
        check(len(ntfs) == 1 and ntfs[0] > 0, row)
        events = [
            f"event=45425331 cmd={n} rd={size} writes=0 wr=0 flush=0 ntfs={ntfs[0]} errors=0",
            "event=03000000 cmd=6 rd=34304 writes=0 wr=0 flush=0 ntfs=0 errors=0",
            "event=57000019 cmd=10 rd=100864 writes=1 wr=65536 flush=0 ntfs=1 errors=0",
            "event=464c5331 cmd=10 rd=100864 writes=1 wr=65536 flush=1 ntfs=1 errors=0",
            "event=464c5331 cmd=10 rd=100864 writes=1 wr=65536 flush=2 ntfs=1 errors=0",
            "event=54455354 cmd=11 rd=166400 writes=1 wr=65536 flush=2 ntfs=129 errors=0",
        ]
    else:
        check(f"LAB EBS cmd={n} rd={one} multi={multi} bytes={size} bad=0" in log, log)
        if crc:
            check(f"Injected lab data CRC at {N - 1}" in log, log)
            events = ["event=03000004 cmd=3 rd=3 multi=0 bytes=1024 bad=0"]
        else:
            events = [
                "event=03000000 cmd=6 rd=3 multi=2 bytes=34304 bad=0",
                "event=54455354 cmd=8 rd=4 multi=3 bytes=100352 bad=0",
            ]
    if dma:
        events = events[:2] + [
            f"event=444d410{dma} cmd=7 rd={34304 if dma == 1 else 99840} "
            "writes=0 wr=0 flush=0 ntfs=0 errors=0"
        ]
    rows = [s[s.index("event=") :] for s in log.splitlines() if "event=" in s and "READDMA " not in s]
    check(rows == events, log)
    counters = [s.split("READDMA ")[1] for s in log.splitlines() if "READDMA " in s]
    check(bool(counters) == (dma is not None), log)
    if dma is not None:
        totals = [(0, 0, 0, 0), (0, 0, 0, 0)]
        if dma:
            totals.append((1, int(dma != 1), 0 if dma == 1 else 65536, 8 if dma == 5 else 9))
        else:
            totals += [(3, 1, 66560, 0)] * 3 + [(4, 2, 132096, 0)]
        expected = [
            f"{e.split()[0]} starts={a} dual={b} bytes={c} phase={d}"
            for e, (a, b, c, d) in zip(events, totals, strict=True)
        ]
        check(counters == expected, log)
    print("PASS", mode, "UEFI", n, "commands", size, "B -> ExitBootServices ->", specific, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("edk2", "readonly", "overlay", "readonly-fd", "overlay-fd"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    fw = [p.read_bytes() for p in (args.readonly_fd, args.overlay_fd)]
    reference = json.loads((ROOT / "docs/results/windows-virtual-board.json").read_bytes())
    actual = audit(*fw)
    check(
        all(actual[k] == reference[k] for k in ("hardware_test", "readonly", "overlay")),
        "Rebuild both virtual firmware images with the pinned toolchain",
    )
    for cow, emulator in ((False, args.readonly), (True, args.overlay)):
        with tempfile.TemporaryDirectory(prefix="a05-board-") as temp:
            folder = Path(temp).resolve()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("A05_", "MTOOLS"))}
            env.update(HOME=str(folder), MTOOLSRC="/dev/null")
            binary = emulator.resolve(strict=True)
            (folder / "board.fd").write_bytes(fw[cow])
            trees(folder, binary, env)
            build(folder, args.edk2.resolve(strict=True) / "MdePkg/Include", cow)
            base = medium(folder, cow, env)
            before = sha(base)
            launch(folder, binary, env, "overlay" if cow else "read")
            if cow:
                run(folder, "qemu-img", "check", "-q", "-f", "qcow2", "test-cow.qcow2")
                run(
                    folder,
                    "qemu-img",
                    "compare",
                    "-q",
                    "-f",
                    "qcow2",
                    "-F",
                    "qcow2",
                    "expected.qcow2",
                    "test-cow.qcow2",
                )
                # Both negative images start with exactly one altered sector.
                negative = folder / "negative"
                negative.mkdir(mode=0o700)
                for name in ("expected.qcow2", "test-cow.qcow2"):
                    run(
                        negative,
                        "qemu-img",
                        "create",
                        "-q",
                        "-f",
                        "qcow2",
                        "-F",
                        "qcow2",
                        "-b",
                        base,
                        name,
                    )
                    run(
                        negative,
                        "qemu-io",
                        "-f",
                        "qcow2",
                        "-c",
                        f"write -q -P 0x5a {50898944 * 512} 512",
                        name,
                    )
                launch(folder, binary, env, "marker")
                run(
                    negative,
                    "qemu-img",
                    "compare",
                    "-q",
                    "-f",
                    "qcow2",
                    "-F",
                    "qcow2",
                    "expected.qcow2",
                    "test-cow.qcow2",
                )
            else:
                launch(folder, binary, env, "postcrc")
                launch(folder, binary, env, "crc")
            check(before == sha(base), "Guest changed the immutable base")
            print("PASS immutable base", "and exact overlay" if cow else "after three boots", flush=True)


if __name__ == "__main__":
    main()
