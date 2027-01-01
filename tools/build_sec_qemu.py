"""Build the A05 SEC integration or its QEMU validation image against pinned EDK II."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent


def prepare_qemu(workspace, edk2):
    """Create the virtual platform overlay without editing upstream or the native target."""
    prepi = workspace / "ArmVirtPkg" / "PrePi"
    prepi.mkdir(parents=True, exist_ok=True)
    upstream = edk2 / "ArmVirtPkg"

    def rewrite(text, original, replacement):
        if text.count(original) != 1:
            raise ValueError(f"Expected exactly one upstream occurrence of {original!r}")
        return text.replace(original, replacement)

    for source in (upstream / "PrePi").iterdir():
        if source.is_file():
            shutil.copyfile(source, prepi / source.name)
    entry = prepi / "ModuleEntryPoint.S"
    original = entry.read_text(encoding="utf-8")
    begin = original.index("// Check if we can install the stack")
    end = original.index("_GetStackBase:", begin)
    entry_text = original[:begin] + """  // Reuse the temporary stack inside the loaded firmware while reading the DTB.
  mov   x0, x28
  LDR_LIT(x1, PcdGet64 (PcdFdBaseAddress))
  MOV32 (w2, FixedPcdGet32 (PcdFdSize))
  MOV32 (w3, FixedPcdGet32 (PcdSystemMemoryUefiRegionSize))
  bl    ASM_PFX(A05FindEarlyMemoryBase)
  cbz   x0, _NeverReturn
  mov   x21, x0
  MOV32 (w4, FixedPcdGet32 (PcdSystemMemoryUefiRegionSize))
  add   x1, x21, x4

""" + original[end:]
    # Bound the copy so it cannot overwrite the temporary stack below the FV.
    entry_text = rewrite(
        entry_text, "  bl    CopyFdt\n", "  bl    A05CopyQemuFdt\n  cbz   w0, _NeverReturn\n",
    )
    entry.write_text(entry_text, encoding="utf-8")
    shutil.copyfile(ROOT / "tests" / "SecMemoryQemu.c", prepi / "SecMemoryQemu.c")
    for filename in ("Memory.c", "Memory.h", "MemoryHobsQemu.c"):
        shutil.copyfile(ROOT / "A05Pkg" / "Sec" / filename, prepi / filename)
    inf = prepi / "ArmVirtPrePiUniCoreRelocatable.inf"
    content = inf.read_text(encoding="utf-8")
    content = rewrite(content, "  FdtParser.c\n", "  FdtParser.c\n  SecMemoryQemu.c\n  MemoryHobsQemu.c\n  Memory.c\n  Memory.h\n")
    content = rewrite(content, "[Packages]\n", "[Packages]\n  A05Pkg/A05Pkg.dec\n  UefiCpuPkg/UefiCpuPkg.dec\n")
    content = rewrite(content, "[LibraryClasses]\n",
                      "[LibraryClasses]\n  A05EarlyMemoryLib\n  A05PlatformMmioLib\n  ArmMmuLib\n")
    content = rewrite(content, "[Guids]\n", "[Guids]\n  gA05DiagnosticFramebufferGuid\n")
    inf.write_text(content, encoding="utf-8")

    main_source = prepi / "PrePi.c"
    content = rewrite(
        main_source.read_text(encoding="utf-8"), '#include "PrePi.h"\n',
        '#include "PrePi.h"\n\n'
        '#include "Memory.h"\n'
        "EFI_STATUS EFIAPI A05BuildMemoryHobs (CONST VOID *Fdt, UINT64 ImageBase, UINT32 ImageSize, A05_MEMORY_RANGE *Display);\n"
        "VOID BuildMemoryTypeInformationHob (VOID);\n",
    )
    content = rewrite(
        content,
        "  Status = MemoryPeim (UefiMemoryBase, FixedPcdGet32 (PcdSystemMemoryUefiRegionSize));\n"
        "  ASSERT_EFI_ERROR (Status);\n",
        "  A05_MEMORY_RANGE Display;\n"
        "  Status = A05BuildMemoryHobs ((CONST VOID *)(UINTN)PcdGet64 (PcdDeviceTreeInitialBaseAddress),\n"
        "                              PcdGet64 (PcdFdBaseAddress), PcdGet32 (PcdFdSize), &Display);\n"
        "  if (EFI_ERROR (Status)) {\n"
        "    CpuDeadLoop ();\n"
        "  }\n"
        "  Status = A05ConfigureMmu ((CONST VOID *)(UINTN)PcdGet64 (PcdDeviceTreeInitialBaseAddress),\n"
        "                               PcdGet64 (PcdFdBaseAddress), PcdGet32 (PcdFdSize),\n"
        "                               PcdGet64 (PcdFvBaseAddress), PcdGet32 (PcdFvSize), "
        "TRUE, FALSE, 0, &Display);\n"
        "  if (EFI_ERROR (Status)) {\n"
        "    CpuDeadLoop ();\n"
        "  }\n"
        "  if (FeaturePcdGet (PcdPrePiProduceMemoryTypeInformationHob)) {\n"
        "    BuildMemoryTypeInformationHob ();\n"
        "  }\n",
    )
    content = rewrite(
        content,
        "  SerialPortInitialize ();\n",
        "  SerialPortInitialize ();\n"
        '  DEBUG ((DEBUG_INFO, "A05 SEC pool base: 0x%Lx\\n", (UINT64)UefiMemoryBase));\n',
    )
    main_source.write_text(content, encoding="utf-8")

    # Keep the same package-relative paths for the FDF and its local includes.
    for source in upstream.iterdir():
        if source.is_file():
            shutil.copyfile(source, workspace / "ArmVirtPkg" / source.name)
        elif source.name != "PrePi":
            link = workspace / "ArmVirtPkg" / source.name
            if not link.exists():
                link.symlink_to(source, target_is_directory=True)
    dsc = workspace / "ArmVirtPkg" / "ArmVirtQemuKernel.dsc"
    content = rewrite(dsc.read_text(encoding="utf-8"), "[LibraryClasses.common]\n",
                      "[LibraryClasses.common]\n"
                      "  A05EarlyMemoryLib|A05Pkg/Library/A05EarlyMemoryLib/A05EarlyMemoryLib.inf\n"
                      "  A05PlatformMmioLib|A05Pkg/Library/A05PlatformMmioLib/A05PlatformMmioLib.inf\n")
    dsc.write_text(content, encoding="utf-8")

    fdf = workspace / "ArmVirtPkg" / "ArmVirtQemuKernel.fdf"
    content = fdf.read_text(encoding="utf-8")
    for old, new in (
        ("0x1f8000", "0x180000"),
        ("0x2f8000", "0x280000"),
        ("0x00000000|0x00008000", "0x00000000|0x00080000"),
        ("0x00008000|$(FVMAIN_COMPACT_SIZE)", "0x00080000|$(FVMAIN_COMPACT_SIZE)"),
        ("0xff, 0x1f, 0x00, 0x14,", "0xff, 0xff, 0x01, 0x14,"),
        ("b 0x8000", "b 0x80000"),
        ("round it up to 32 KB", "round it up to 512 KiB"),
    ):
        content = rewrite(content, old, new)
    fdf.write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edk2", type=Path, required=True, help="Full, clean upstream checkout with initialized submodules.")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--release", action="store_true", help="Select the RELEASE build target.")
    parser.add_argument("--phone", action="store_true", help="Build the Galaxy A05 SEC-to-DXE diagnostic image.")
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument("--emmc-read", action="store_true", help="MSDC0 read-only PIO diagnostic")
    storage.add_argument("--emmc-dma", action="store_true", help="Separate experimental MSDC0 DMA read test")
    storage.add_argument("--emmc-clock", action="store_true", help="DMA diagnostic with guarded MSDC0 clock output")
    storage.add_argument("--emmc-gpt", action="store_true", help="Clock diagnostic with GPT checks and three read rounds")
    storage.add_argument("--emmc-verify", action="store_true", help="Check the complete DMA read plan against PIO first")
    storage.add_argument("--emmc-crc", action="store_true", help="Also require CRCs of the A055MUBUGDZB2 reference data")
    storage.add_argument("--emmc-system", action="store_true", help="Audit each timed row on the paired system window")
    storage.add_argument("--qemu-overlap", action="store_true", help="QEMU-only, overlap cache maintenance with DMA")
    storage.add_argument("--qemu-crosscheck", action="store_true", help="QEMU-only backup GPT check by DMA and PIO")
    storage.add_argument("--qemu-scsi", action="store_true", help="QEMU-only SCSI read window on the P18 path")
    storage.add_argument("--emmc-rescan", action="store_true", help="Repeat fixed GPT tail reads with CMD18 and CMD17")
    storage.add_argument("--emmc-tail", action="store_true", help="Compare bounded copies of the GPT after the PIO handoff")
    storage.add_argument("--emmc-reopen", action="store_true", help="Hand off to the independent ARM64 PIO reader after verified DMA")
    storage.add_argument("--emmc-pll", action="store_true", help="Also observe both PLL divider candidates read-only")
    storage.add_argument("--emmc-observe", action="store_true", help="Repeat the GPT header and sample the clock selectors")
    parser.add_argument("--services", choices=("board", "qemu-el1", "qemu-el2", "qemu-ram",
                                               "qemu-shell", "qemu-linux", "qemu-ramboot"),
                        help="Include BDS and the EFI self-test with the selected interrupt map.")
    parser.add_argument("--phone-uart", action="store_true",
                        help="Use UART0 when its clock and pinmux are known to be ready.")
    args = parser.parse_args()
    profile = ("qemu-crosscheck" if args.qemu_crosscheck else "qemu-scsi" if args.qemu_scsi else "emmc-rescan" if args.emmc_rescan else "emmc-tail" if args.emmc_tail else "emmc-reopen" if args.emmc_reopen else "emmc-pll" if args.emmc_pll else "emmc-observe" if args.emmc_observe else "qemu-overlap" if args.qemu_overlap else
               "emmc-system" if args.emmc_system else "emmc-crc" if args.emmc_crc else "emmc-verify" if args.emmc_verify
               else "emmc-gpt" if args.emmc_gpt
               else "emmc-clock" if args.emmc_clock
               else "emmc-dma" if args.emmc_dma
               else "emmc-read" if args.emmc_read else None)
    if profile and (not args.phone or args.services or args.phone_uart):
        parser.error("MSDC diagnostics require --phone without --services or --phone-uart.")
    if args.phone_uart and not args.phone:
        parser.error("--phone-uart requires --phone.")
    if args.services and not args.phone:
        parser.error("--services requires --phone.")
    if args.services and args.services != "board" and args.phone_uart:
        parser.error("The QEMU services profiles have no physical UART.")
    edk2 = args.edk2.resolve(strict=True)
    lock = json.loads((ROOT / "sources.lock.json").read_text(encoding="utf-8"))["edk2"]

    def git(*command):
        return subprocess.check_output(["git", "-C", edk2, *command], text=True).strip()

    if git("rev-parse", "HEAD") != lock["commit"] or git("remote", "get-url", "origin") != lock["url"]:
        parser.error("The EDK II checkout must match sources.lock.json.")
    if git("status", "--porcelain", "--untracked-files=no"):
        parser.error("Use an unmodified EDK II checkout.")
    if args.jobs < 1:
        parser.error("--jobs must be positive.")

    variant = "sec-phone-uart" if args.phone_uart else "sec-phone" if args.phone else "sec-qemu"
    if profile:
        variant += "-emmc" if args.emmc_read else "-" + profile
    if args.services:
        variant += "-services-" + args.services
    workspace = (args.workspace or ROOT / "build" / variant).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    target = "RELEASE" if args.release else "DEBUG"
    options = []
    if args.phone:
        platform = "A05Pkg/GalaxyA05.dsc"
        output = "GalaxyA05"
        image = "GALAXY_A05.fd"
        if profile:
            options = ["-D", "A05_EMMC_READ=TRUE"]
            output = "GalaxyA05-Emmc"
            image = "GALAXY_A05_EMMC.fd"
            if profile != "emmc-read":
                suffix = profile.split("-", 1)[1].upper()
                output += suffix.title()
                image = f"GALAXY_A05_EMMC_{suffix}.fd"
                # Independent descendants of SYSTEM. Never pull the experimental
                # cache path into an image intended for the physical board.
                branch = "CROSSCHECK" if args.qemu_crosscheck else "SCSI" if args.qemu_scsi else "RESCAN" if args.emmc_rescan else "TAIL" if args.emmc_tail else "REOPEN" if args.emmc_reopen else "PLL" if args.emmc_pll else "OBSERVE" if args.emmc_observe else "OVERLAP"
                for feature in ("DMA", "CLOCK", "GPT", "VERIFY", "CRC", "SYSTEM", branch):
                    options += ["-D", f"A05_EMMC_{feature}=TRUE"]
                    if feature == suffix:
                        break
        if args.phone_uart:
            options = ["-D", "A05_UART=TRUE"]
        if args.services:
            level = {"qemu-el1": 1, "qemu-el2": 2}.get(args.services, 0)
            output = f"GalaxyA05-Services-{level}"
            image = f"A05_LAB_EL{level}.fd" if level else "GALAXY_A05_SERVICES.fd"
            options += ["-D", "A05_SERVICES=TRUE", "-D", f"A05_VIRTUAL_EL={level}"]
            if args.services in ("qemu-ram", "qemu-shell", "qemu-linux", "qemu-ramboot"):
                lab = args.services.removeprefix("qemu-")
                output = "GalaxyA05-Lab" + lab.title()
                image = f"A05_LAB_{lab.upper()}.fd"
                options += ["-D", "A05_LAB_RAM=TRUE"]
                if lab in ("shell", "linux", "ramboot"):
                    options += ["-D", "A05_LAB_SHELL=TRUE"]
                if lab in ("linux", "ramboot"):
                    options += ["-D", "A05_LAB_LINUX=TRUE"]
                if lab == "ramboot":
                    output = "GalaxyA05-LabRamBoot"
                    options += ["-D", "A05_LAB_RAMBOOT=TRUE"]
    else:
        prepare_qemu(workspace, edk2)
        platform = "ArmVirtPkg/ArmVirtQemuKernel.dsc"
        output = "ArmVirtQemuKernel-AArch64"
        image = "QEMU_EFI.fd"

    env = os.environ.copy()
    # Also sets the base time of TianoCore's RAM-backed virtual clock.
    env.setdefault("SOURCE_DATE_EPOCH", "1788134400")
    env["WORKSPACE"] = str(workspace)
    env["EDK_TOOLS_PATH"] = str(edk2 / "BaseTools")
    env["PACKAGES_PATH"] = os.pathsep.join((str(edk2), str(ROOT)))
    env.setdefault("GCC_AARCH64_PREFIX", "aarch64-linux-gnu-")
    subprocess.run(
        ["bash", "-ec", 'setup="$1/edksetup.sh"; shift; args=("$@"); set --; source "$setup"; '
         'exec build "${args[@]}"', "build-a05", edk2, "-p", platform, "-a", "AARCH64",
         "-t", "GCC", "-b", target, "-n", str(args.jobs), *options],
        cwd=workspace, env=env, check=True,
    )
    result = workspace / "Build" / output / f"{target}_GCC" / "FV" / image
    if args.phone:
        from inspect_fd import inspect_fd
        expected = profile or (args.services or "minimal") + ("-uart" if args.phone_uart else "")
        report = inspect_fd(result.read_bytes())
        if report.profile != expected:
            parser.error(f"Requested {expected}, built {report.profile}")
        print(f"Checked {report.profile}, {len(report.modules)} DXE modules, SHA-256 {report.sha256}")
    print(result.resolve(strict=True))


if __name__ == "__main__":
    main()
