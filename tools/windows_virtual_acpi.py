"""Generate a small ACPI board description only for the two virtual MSDC models.

Read a known factory DTB locally. Emit synthetic tables, never firmware blobs
or a description suitable for booting the physical A05.
"""

import hashlib
import json
from pathlib import Path
import struct
import subprocess as sp
import tempfile

PIN = "1d516a1d2e887fa6a72bf44f1fab9fa4d317964cc8b67287fd431f628bc3885e"
FMT = "<4sIBB6s8sI4sI"


def check(c, t):
    if not c:
        raise ValueError(t)


def collect(fdt, model):
    check(model in ("readonly", "overlay"), "Unexpected storage model")
    check(
        fdt.is_file() and not fdt.is_symlink() and hashlib.sha256(fdt.read_bytes()).hexdigest() == PIN,
        "Expected lab reference DTB",
    )

    def get(node, key, kind="x"):
        raw = sp.check_output(["fdtget", "-t" + kind, str(fdt), node, key], text=True).strip()
        return [int(x, 16) for x in raw.split()] if kind == "x" else raw

    def text(node, key):
        return get(node, key, "s")

    def pp(node):
        num = get(node, "interrupts")
        check(len(num) % 4 == 0 and num, "Missing IRQ cells")
        irq = []
        for i in range(0, len(num), 4):
            ty, n, f, r = num[i : i + 4]
            check(ty == 1 and n < 16 and f in (4, 8) and r == 0, "Expected level PPI")
            irq.append((16 + n, 2 if f == 8 else 0))
        return irq

    cpus = sp.check_output(["fdtget", "-l", str(fdt), "/cpus"], text=True).splitlines()
    cpus = sorted(
        (get("/cpus/" + n, "reg")[0], text("/cpus/" + n, "compatible"))
        for n in cpus
        if n.startswith("cpu@")
    )
    check([p for p, c in cpus] == [i << 8 for i in range(8)], "MPIDR mismatch")
    check([c for p, c in cpus] == ["arm,cortex-a55"] * 6 + ["arm,cortex-a75"] * 2, "Core types")
    check(text("/psci", "method") == "smc" and text("/psci", "compatible") == "arm,psci-1.0", "PSCI")
    ic = "/interrupt-controller"
    check(text(ic, "compatible") == "arm,gic-v3", "GICv3 required")
    gic = get(ic, "reg")
    check(gic[:8] == [0, 0x0C000000, 0, 0x40000, 0, 0x0C040000, 0, 0x200000], "GIC layout")
    check(text("/timer", "compatible") == "arm,armv8-timer", "Timer type")
    hz = get("/timer", "clock-frequency")[0]
    check(hz == 13000000, "Timer frequency")
    gsiv = pp("/timer")
    check(gsiv == [(29, 2), (30, 2), (27, 2), (26, 2)], "Timer rows")
    check(pp("/pmu") == [(23, 2)] and pp(ic) == [(25, 0)], "PMU / maintenance")
    return dict(
        dtb_sha256=PIN,
        hardware_cpus=cpus,
        emulated_cpus=["cortex-a55"] * 8,
        psci="smc",
        gicd=gic[1],
        gicr=gic[5],
        gicr_length=gic[7],
        timer_hz=hz,
        timers_gsiv_flags=gsiv,
        maintenance_gsiv=pp(ic)[0][0],
        pmu_gsiv=pp("/pmu")[0][0],
        overlay=model == "overlay",
        pcie_exposed=False,
        acpi_test_id="LABM0002" if model == "overlay" else "LABM0001",
        simulated_mmio=0x0BA00000,
    )


def acpi(sig, rev, body):
    check(len(sig) == 4, "Table id")
    raw = bytearray(
        struct.pack(FMT, sig, 36 + len(body), rev, 0, b"A05LAB", b"VIRTUAL ", 1, b"LAB ", 1) + body
    )
    raw[9] = (-sum(raw)) & 255
    return bytes(raw)


def madt(c):
    body = bytearray(8)
    body += struct.pack("<BBHIQIB3x", 12, 24, 0, 0, c["gicd"], 0, 3)
    for i, (mpidr, model) in enumerate(c["hardware_cpus"]):
        # MADT revision 5 (ACPI 6.4), 80-byte GICC. PMU and VGIC are PPIs.
        entry = bytearray(80)
        struct.pack_into("<BBHIIIII", entry, 0, 11, 80, 0, i, i, 1, 0, c["pmu_gsiv"])
        struct.pack_into("<I", entry, 56, c["maintenance_gsiv"])
        struct.pack_into("<Q", entry, 68, mpidr)
        body += entry
    body += struct.pack("<BBHQI", 14, 16, 0, c["gicr"], c["gicr_length"])
    return acpi(b"APIC", 5, body)


def gtdt(c):
    b = bytearray(struct.pack("<QI", 2**64 - 1, 0))
    for irq, flags in c["timers_gsiv_flags"]:
        b += struct.pack("<II", irq, flags)
    b += struct.pack("<QIIII", 2**64 - 1, 0, 0, 0, 0)
    return acpi(b"GTDT", 3, b)


def fadt():
    # Leave X_DSDT empty. AcpiTableDxe inserts the address and recomputes
    # the checksum after DSDT is copied into ACPI reclaim memory.
    b = bytearray(276 - 36)
    b[45 - 36] = 8
    struct.pack_into("<I", b, 112 - 36, 1 << 20)
    struct.pack_into("<H", b, 129 - 36, 1)
    b[131 - 36] = 3
    return acpi(b"FACP", 6, b)


def dsdt(c, tmp):
    s = 'DefinitionBlock ("", "DSDT", 2, "A05LAB", "VIRTUAL ", 0x00000001)\n{\n    Scope (\\_SB)\n    {\n'
    for i, cpu in enumerate(c["hardware_cpus"]):
        s += f'        Device (CP{i:02d})\n        {{\n            Name (_HID, "ACPI0007")\n            Name (_UID, {i})\n        }}\n'
    # This ID is for a synthetic PIO endpoint. Never assign a standard
    # SD host _CID to MSDC. Their register layouts are incompatible.
    s += """
        Device (MSD0)
        {
            Name (_HID, "LABM0002")
            Name (_UID, Zero)
            Name (_DDN, "A05 virtual MSDC PIO lab")
            Name (_STA, 0x0F)
            Name (_CRS, ResourceTemplate ()
            {
                Memory32Fixed (ReadWrite, 0x0BA00000, 0x00001000)
            })
        }
    }
}
"""
    s = s.replace("LABM0002", c["acpi_test_id"])
    (tmp / "cores.asl").write_text(s)
    sp.run(["iasl", "-we", "cores.asl"], cwd=tmp, check=True, stdout=sp.DEVNULL)
    return (tmp / "cores.aml").read_bytes(), s


def make(fdt, folder, model):
    c = collect(fdt, model)
    with tempfile.TemporaryDirectory(prefix="lab-acpi-") as d:
        tmp = Path(d)
        aml, asl = dsdt(c, tmp)
        arrays = {"Dsdt": aml, "Fadt": fadt(), "Madt": madt(c), "Gtdt": gtdt(c)}
        h = "// Generated by windows_virtual_acpi.py exclusively for the A05 QEMU test.\n"
        for name, data in arrays.items():
            check(
                sum(data) % 256 == 0 and len(data) == struct.unpack_from("<I", data, 4)[0],
                "Table integrity",
            )
            dest = tmp / (name + ".dat")
            dest.write_bytes(data)
            report = sp.run(
                ["iasl", "-d", dest.name], cwd=tmp, stdout=sp.PIPE, stderr=sp.STDOUT, text=True
            )
            check(
                report.returncode == 0
                and "Error" not in report.stdout
                and "Bad checksum" not in report.stdout,
                report.stdout,
            )
            h += "STATIC UINT8 mBoard" + name + "[] = {\n"
            for i in range(0, len(data), 12):
                h += "  " + "".join(f"0x{v:02X}, " for v in data[i : i + 12]).rstrip() + "\n"
            h += "};\n"
        c["templates"] = {
            n: dict(size=len(v), sha256=hashlib.sha256(v).hexdigest()) for n, v in arrays.items()
        }
    (folder / "BoardTables.h").write_text(h)
    (folder / "cores.asl").write_text(asl)
    (folder / "board-model.json").write_text(json.dumps(c, indent=2) + "\n")
    return c
