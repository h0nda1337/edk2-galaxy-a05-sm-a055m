"""Build an isolated QEMU virt with GICv3 windows at the SM-A055M addresses."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess

VERSION = "10.0.13"
ARCHIVE_SHA256 = "4a59b74dac7ead8b162a7c4595dcbbeebe989b90c89cfe6bb4dec5447342f6fa"
VIRT_SHA256 = "25ba8b095c0999cc1e2e9b89e9e75e990c8aa74da2a54c48914f30befdc0e67c"
WINDOWS = {
    # Keep the unrelated platform bus out of both GIC windows.
    "VIRT_PLATFORM_BUS": (0x0D000000, 0x01000000),
    "VIRT_GIC_DIST": (0x0C000000, 0x00040000),
    "VIRT_GIC_REDIST": (0x0C040000, 0x00200000),
}
CONFIGURE = [
    "--target-list=aarch64-softmmu", "--without-default-features",
    "--without-default-devices", "--with-devices-aarch64=a05",
    "--enable-tcg", "--enable-fdt=system", "--disable-download",
    "--disable-debug-info", "--disable-werror", "--disable-docs",
]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def configure_source(source, msdc_model=False, windows_model=None):
    virt = source / "hw/arm/virt.c"
    if sha256(virt) != VIRT_SHA256:
        raise ValueError("Unexpected original virt.c")
    content = virt.read_text(encoding="utf-8")
    for name, (address, size) in WINDOWS.items():
        pattern = rf"(?m)^(\s*\[{name}\]\s*=\s*\{{)\s*0x[0-9a-fA-F]+,\s*0x[0-9a-fA-F]+(\s*\}},)"
        content, count = re.subn(pattern, rf"\g<1> 0x{address:08x}, 0x{size:08x}\g<2>", content)
        if count != 1:
            raise ValueError(f"Expected one {name} window")
    if msdc_model and windows_model:
        raise ValueError("Select only one test device")
    if msdc_model or windows_model:
        name = {None: "a05-msdc.inc", "readonly": "a05-lab-read.inc",
                "overlay": "a05-lab-cow.inc", "dma": "a05-lab-cow.inc"}[windows_model]
        fixture = Path(__file__).resolve().parents[1] / "tests/fixtures" / name
        data = fixture.read_bytes()
        if windows_model == "dma":
            helper = fixture.with_name("a05-lab-dma.inc")
            (virt.parent / helper.name).write_bytes(helper.read_bytes())
            data = b"#define A05_DMA_MODEL 1\n" + data
        (virt.parent / fixture.name).write_bytes(data)
        start = "static void machvirt_init(MachineState *machine)"
        gic = "    create_gic(vms, sysmem);"
        if content.count(start) != 1 or content.count(gic) != 1:
            raise ValueError("Unexpected QEMU virt initialization")
        init = "a05_lab_init" if windows_model else "a05_msdc_init"
        content = content.replace(start, f'#include "{name}"\n\n' + start)
        content = content.replace(gic, gic + f"\n    {init}(sysmem);")
        if windows_model:
            affinity = "    return arm_build_mp_affinity(idx, clustersz);"
            if content.count(affinity) != 1:
                raise ValueError("Unexpected virt CPU topology")
            content = content.replace(affinity, """    /* A05 MPIDRs step by 0x100. */
    if (vms->gic_version == VIRT_GIC_VERSION_3) {
        clustersz = 1;
    }
""" + affinity)
    virt.write_text(content, encoding="utf-8")
    config = source / "configs/devices/aarch64-softmmu/a05.mak"
    config.write_text("CONFIG_ARM_VIRT=y\nCONFIG_GENERIC_LOADER=y\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help=f"Official qemu-{VERSION}.tar.xz")
    parser.add_argument("--workspace", type=Path, required=True, help="New directory on a Linux filesystem")
    parser.add_argument("--jobs", type=int, default=4)
    devices = parser.add_mutually_exclusive_group()
    devices.add_argument("--msdc-model", action="store_true",
                         help="Add a synthetic read-only MSDC0 test device to the isolated emulator")
    devices.add_argument("--windows-model", choices=("readonly", "overlay", "dma"),
                         help="Isolated, synthetic Windows handoff device on the lab bus")
    parser.add_argument("--plugins", action="store_true",
                        help="Enable optional TCG instrumentation such as tests/fixtures/a05-ivac.c")
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    workspace = args.workspace.resolve()
    if args.jobs < 1 or workspace.exists():
        parser.error("Provide a new workspace and a positive job count.")
    if sha256(archive) != ARCHIVE_SHA256:
        parser.error("The archive does not match the pinned upstream release.")
    workspace.mkdir(mode=0o700, parents=True)
    source = workspace / f"qemu-{VERSION}"
    # The release bundles unrelated firmware sources with absolute symlinks.
    # No bundled ROM or EDK II copy is used by this single-target emulator.
    subprocess.run(["tar", "--no-same-owner", "--no-same-permissions",
                    f"--exclude=qemu-{VERSION}/roms/*", "-xJf", archive, "-C", workspace],
                   check=True)
    configure_source(source, args.msdc_model, args.windows_model)
    build = workspace / "build"
    build.mkdir()
    extra = ["--enable-plugins"] if args.plugins else []
    subprocess.run([source / "configure", *CONFIGURE, *extra], cwd=build, check=True)
    subprocess.run(["ninja", "-j", str(args.jobs), "qemu-system-aarch64"], cwd=build, check=True)
    print(build / "qemu-system-aarch64")


if __name__ == "__main__":
    main()
