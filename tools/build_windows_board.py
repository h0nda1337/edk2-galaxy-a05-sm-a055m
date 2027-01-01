"""Build a separate QEMU-only UEFI firmware for the ARM64 storage laboratory.

Leave the phone package, upstream edk2 checkout and normal output directories
alone. Windows installation media and disk images are not inputs to this build.
"""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess as sp

from windows_virtual_acpi import make, check

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "Windows" / "VirtualBoard"
EDK_REVISION = "2970e5699ba6267f3384ffab20f96647578aebc8"


def prepare(t, board, model):
    repo = REPO
    root = t / "source"
    pkg = root / "A05Pkg"
    pkg.mkdir(parents=True, exist_ok=False)
    overlay = model == "overlay"
    prefix = f"#define A05_VIRTUAL_OVERLAY {int(overlay)}\n".encode("ascii")
    config = make(board, t, model)
    print("Validated ACPI tables for", config["acpi_test_id"])

    def write(p, data):
        p.write_bytes(data)

    def edit(name, old, new):
        p = pkg / name
        data = p.read_text()
        if data.count(old) != 1:
            raise KeyError((name, old, data.count(old)))
        write(p, data.replace(old, new).encode())

    for f in (repo / "A05Pkg").rglob("*"):
        if f.is_symlink():
            raise ValueError("Unexpected link in A05Pkg")
        if not f.is_file():
            continue
        p = root / f.relative_to(repo)
        p.parent.mkdir(parents=True, exist_ok=True)
        write(p, f.read_bytes().replace(b"\r\n", b"\n"))
    edit("GalaxyA05.dsc", "Build/GalaxyA05-LabLinux", "Build/A05WinLab")
    edit("GalaxyA05.fdf", "[FD.A05_LAB_LINUX]", "[FD.A05_WIN_LAB]")
    edit("Sec/Sec.c", '"a05,linux-test"', '"a05,win-board-check-lab"')
    # Check the machine DTB before building ACPI. PCI is not exposed through ACPI.
    edit(
        "Sec/LabLinux.c",
        'CheckDevice ("arm,pl011", 0x09000000, SIZE_4KB) &&',
        'CheckDevice ("pci-host-ecam-generic", 0x4010000000ULL, SIZE_256MB) &&\n         CheckDevice ("arm,pl011", 0x09000000, SIZE_4KB) &&',
    )
    edit(
        "Sec/LabLinux.c",
        "CheckDevice (\n  IN CONST CHAR8  *Name,\n  IN UINT32       Base,",
        "CheckDevice (\n  IN CONST CHAR8  *Name,\n  IN UINT64       Base,",
    )
    edit(
        "Sec/LabLinux.c",
        "((Reg[0] | Reg[2]) == 0) &&\n         (Fdt32ToCpu (Reg[1]) == Base)",
        "(Reg[2] == 0) &&\n         ((((UINT64)Fdt32ToCpu (Reg[0]) << 32) | Fdt32ToCpu (Reg[1])) == Base)",
    )
    # Preserve stock SMC.
    edit(
        "Sec/MemoryHobsQemu.c",
        "    while (Cursor < End) {",
        """    if ((Cursor == 0x40000000ULL) && (End >= 0x40080000ULL)) {
      BuildResourceDescriptorHob (
        EFI_RESOURCE_MEMORY_RESERVED,
        EFI_RESOURCE_ATTRIBUTE_PRESENT,
        Cursor, SIZE_512KB
        );
      Cursor += SIZE_512KB;
    }
    while (Cursor < End) {""",
    )
    edit(
        "Sec/MemoryHobsQemu.c",
        "EFI_RESOURCE_ATTRIBUTE_PRESENT | EFI_RESOURCE_ATTRIBUTE_INITIALIZED,\n          Cursor,",
        "EFI_RESOURCE_ATTRIBUTE_PRESENT,\n          Cursor,",
    )
    edit(
        "Sec/LabLinux.c",
        "ResourceAttribute |= EFI_RESOURCE_ATTRIBUTE_WRITE_BACK_CACHEABLE |",
        "ResourceAttribute |= EFI_RESOURCE_ATTRIBUTE_INITIALIZED |\n                                                EFI_RESOURCE_ATTRIBUTE_WRITE_BACK_CACHEABLE |",
    )
    bds = "Drivers/A05Bds/"
    edit(bds + "Bds.h", "A05BootVirtualLinux", "A05BootLabVolume")
    edit(bds + "Console.c", "A05BootVirtualLinux", "A05BootLabVolume")
    edit(bds + "Console.c", "A05 Linux returned", "A05 LAB returned")
    inf = bds + "A05Bds.inf"
    edit(inf, "  Linux.c", "  WinLab.c")
    edit(inf, "[LibraryClasses]", "[LibraryClasses]\n  FileHandleLib")
    edit(
        inf,
        "[Protocols]",
        """[Protocols]
  gEfiAcpiTableProtocolGuid
  gEfiBlockIoProtocolGuid
  gEfiPartitionInfoProtocolGuid""",
    )
    edit(
        inf,
        "[Guids]",
        """[Guids]
  gEfiAcpiTableGuid
  gEfiPartTypeSystemPartGuid""",
    )
    write(pkg / bds / "BoardTables.h", (t / "BoardTables.h").read_bytes())
    write(pkg / bds / "WinLab.c", prefix + (KIT / "WinLab.c").read_bytes().replace(b"\r\n", b"\n"))
    src = pkg / "Drivers/A05Dxe"
    for name in ("ReadTest.h", "Msdc.h"):
        write(pkg / bds / name, (src / name).read_bytes())
    edit(
        bds + "Msdc.h",
        '#include "ReadTest.h"',
        '#include "ReadTest.h"\n#undef A05_MSDC0_BASE\n#define A05_MSDC0_BASE 0x0ba00000U',
    )
    write(
        pkg / bds / "LabCard.c",
        (src / "Msdc.c").read_bytes()
        + b"\n"
        + prefix
        + (KIT / "LabCard.inc").read_bytes().replace(b"\r\n", b"\n"),
    )
    edit(inf, "  WinLab.c", "  WinLab.c\n  LabCard.c")
    edit(inf, "[LibraryClasses]", "[LibraryClasses]\n  IoLib\n  TimerLib")
    edit("Sec/Memory.c", "Count + 7 +", "Count + 8 +")
    edit(
        "Sec/Memory.c",
        "  if ((Devices & A05_QEMU_FW_CFG) != 0) {",
        """  if ((Devices & A05_QEMU_FW_CFG) != 0) {
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      0x0ba00000, 0x0ba00000, SIZE_4KB, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };""",
    )
    edit(
        "LabShell.dsc.inc",
        "[PcdsFixedAtBuild]",
        """[PcdsFixedAtBuild]
  gEmbeddedTokenSpaceGuid.PcdPrePiCpuIoSize|16
  gEfiMdeModulePkgTokenSpaceGuid.PcdSmbiosEntryPointProvideMethod|0x2
  gEfiMdeModulePkgTokenSpaceGuid.PcdSmbiosVersion|0x0300
  gEfiMdeModulePkgTokenSpaceGuid.PcdSmbiosDocRev|0
[PcdsFixedAtBuild]""",
    )
    edit(
        "GalaxyA05.dsc",
        "IoLib|MdePkg/Library/BaseIoLibIntrinsic/BaseIoLibIntrinsic.inf",
        "IoLib|MdePkg/Library/BaseIoLibIntrinsic/BaseIoLibIntrinsicArmVirt.inf",
    )
    drivers = [
        "MdeModulePkg/Universal/SmbiosDxe/SmbiosDxe.inf",
        "OvmfPkg/SmbiosPlatformDxe/SmbiosPlatformDxe.inf",
        "MdeModulePkg/Universal/Acpi/AcpiTableDxe/AcpiTableDxe.inf",
        "MdeModulePkg/Universal/Disk/DiskIoDxe/DiskIoDxe.inf",
        "MdeModulePkg/Universal/Disk/PartitionDxe/PartitionDxe.inf",
        "FatPkg/EnhancedFatDxe/Fat.inf",
    ]
    libs = [
        "DxeHardwareInfoLib|OvmfPkg/Library/HardwareInfoLib/DxeHardwareInfoLib.inf",
        "QemuFwCfgSimpleParserLib|OvmfPkg/Library/QemuFwCfgSimpleParserLib/QemuFwCfgSimpleParserLib.inf",
        "QemuFwCfgS3Lib|OvmfPkg/Library/QemuFwCfgS3Lib/BaseQemuFwCfgS3LibNull.inf",
        "OrderedCollectionLib|MdePkg/Library/BaseOrderedCollectionRedBlackTreeLib/BaseOrderedCollectionRedBlackTreeLib.inf",
        "GptLib|MdeModulePkg/Library/GptLib/GptLib.inf",
    ]
    edit("LabShell.dsc.inc", "[LibraryClasses]", "[LibraryClasses]\n  " + "\n  ".join(libs))
    old = "OvmfPkg/QemuKernelLoaderFsDxe/QemuKernelLoaderFsDxe.inf"
    edit("GalaxyA05.fdf", "  INF " + old, "\n".join("  INF " + v.split(" ")[0] for v in drivers))
    edit(
        "LabShell.dsc.inc",
        "  "
        + old
        + " {\n    <LibraryClasses>\n      NULL|OvmfPkg/Library/BlobVerifierLibNull/BlobVerifierLibNull.inf\n  }",
        "\n".join("  " + v for v in drivers),
    )
    return root


def run(args):
    edk = args.edk2.resolve(strict=True)
    rev = sp.check_output(["git", "-C", edk, "rev-parse", "HEAD"], text=True).strip()
    check(
        rev == EDK_REVISION
        and not sp.check_output(["git", "-C", edk, "status", "--porcelain", "--untracked-files=no"]),
        "Expected the pinned, unmodified edk2 checkout",
    )
    t = args.workspace.resolve()
    check(
        args.jobs > 0
        and not t.exists()
        and not t.is_relative_to(REPO / "A05Pkg")
        and not t.is_relative_to(edk),
        "Choose a fresh output directory outside A05Pkg and edk2 and a positive job count",
    )
    t.mkdir(mode=0o700, parents=True)
    root = prepare(t, args.board, args.model)
    build = t / "build"
    build.mkdir()
    target = "RELEASE"
    env = dict(
        os.environ,
        WORKSPACE=str(build),
        EDK_TOOLS_PATH=str(edk / "BaseTools"),
        PACKAGES_PATH=os.pathsep.join([str(root), str(edk)]),
        GCC_AARCH64_PREFIX="aarch64-linux-gnu-",
        SOURCE_DATE_EPOCH="1798761600" if args.model == "overlay" else "1788134400",
    )
    ops = [
        "A05_SERVICES=TRUE",
        "A05_VIRTUAL_EL=0",
        "A05_LAB_RAM=TRUE",
        "A05_LAB_SHELL=TRUE",
        "A05_LAB_LINUX=TRUE",
    ]
    options = [
        "-p",
        "A05Pkg/GalaxyA05.dsc",
        "-a",
        "AARCH64",
        "-t",
        "GCC",
        "-b",
        target,
        "-n",
        str(args.jobs),
    ]
    for opt in ops:
        options += ["-D", opt]
    sp.run(
        [
            "bash",
            "-ec",
            'setup="$1/edksetup.sh"; shift; args=("$@"); set --; source "$setup"; exec build "\x24{args[@]}"',
            "winlab",
            edk,
            *options,
        ],
        env=env,
        cwd=build,
        check=True,
    )
    fd = build / "Build/A05WinLab" / (target + "_GCC/FV/A05_WIN_LAB.fd")
    check(fd.stat().st_size == 3 * 1024 * 1024, "Unexpected firmware size")
    print("Lab firmware", fd, hashlib.sha256(fd.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", required=True, type=Path)
    parser.add_argument("--board", required=True, type=Path, help="Local reference board.dtb")
    parser.add_argument("--workspace", required=True, type=Path, help="An unused build directory")
    parser.add_argument("--model", choices=("readonly", "overlay"), required=True)
    parser.add_argument("--jobs", type=int, default=4)
    run(parser.parse_args())
