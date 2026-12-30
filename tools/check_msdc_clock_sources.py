"""Cross-check A055MUBUGDZB2 MSDC0 clock indicators using two local ELF modules.

Read-only, offline. The private vendor modules are never executed or copied.
Table sizes here are for this exact board release, not a portable module ABI.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import struct

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "sources.lock.json"
SOURCE = ROOT / "A05Pkg/Drivers/A05Dxe/HostClock.c"


def require(value, message):
    if not value:
        raise ValueError(message)


def stock_file(folder, name):
    entries = json.loads(LOCK.read_text(encoding="utf-8"))["msdc_register_references"]
    refs = [r["sha256"] for r in entries if r.get("file") == "A055MUBUGDZB2 vendor ramdisk lib/modules/" + name]
    data = (folder / name).read_bytes()
    require(refs == [hashlib.sha256(data).hexdigest()], f"Unexpected vendor module: {name}")
    return data


class Table:
    def __init__(self, data, section):
        from elftools.elf.elffile import ELFFile

        elf = ELFFile(io.BytesIO(data))
        self.data = elf.get_section_by_name(section).data()
        self.sym = elf.get_section_by_name(".symtab")
        self.refs = {}
        for rel in elf.get_section_by_name(".rela" + section).iter_relocations():
            sym = self.sym.get_symbol(rel["r_info_sym"])
            pos = sym["st_value"] + rel["r_addend"]
            if sym["st_shndx"] == "SHN_UNDEF":
                value = sym.name
            else:
                target = elf.get_section(sym["st_shndx"])
                if ".str1" in target.name:
                    value = target.data()[pos:].split(b"\0")[0].decode("ascii")
                else:
                    value = (target.name, pos)
            self.refs[rel["r_offset"]] = value

    def rows(self, name, step):
        symbol, = self.sym.get_symbol_by_name(name)
        start, size = symbol["st_value"], symbol["st_size"]
        require(size and size % step == 0 and start + size <= len(self.data), "Unexpected table: " + name)
        return range(start, start + size, step)

    def pointer(self, pos, section):
        ref = self.refs[pos]
        require(isinstance(ref, tuple) and ref[0] == section, "Unexpected relocation")
        return ref[1]

    def word(self, pos):
        return struct.unpack_from("<I", self.data, pos)[0]

    def named(self, name, table, step, field=8):
        match, = (r for r in self.rows(table, step) if self.refs.get(r + field) == name)
        return match


def status_address(check, label):
    row = check.named(label, "rn", 24, 16)
    base = check.pointer(row, ".data")
    require(base in check.rows("rb", 48), "Unknown controller")
    return check.word(base) + check.word(row + 12)


def inspect_clocks(folder):
    soc = Table(stock_file(folder, "clk-mt6768.ko"), ".rodata")
    check = Table(stock_file(folder, "clkchk-mt6768.ko"), ".data")
    top = status_address(check, "CLK_CFG_3")
    require(top == 0x10000070, "Unexpected CLK_CFG_3")
    mask = 0
    gates = []
    for gate, index, bank, bit, shift, width, selector in (
            ("ifr_msdc0", 28, 1, 2, 0, 2, "msdc5hclk"),
            ("ifr_msdc0_clk", 76, 3, 9, 8, 3, "msdc50_0_sel")):
        reg = soc.named(gate, "ifr_clks", 80)
        require(soc.word(reg) == index and soc.data[reg + 48] == bit and
                soc.refs[reg + 56] == "mtk_clk_gate_ops_setclr", "Unexpected gate: " + gate)
        offset = soc.word(soc.pointer(reg + 32, ".rodata"))
        status = status_address(check, f"MODULE_SW_CG_{bank}")
        require(status == 0x10001000 + offset, "Clock checker disagrees with the gate table")
        parent = soc.refs[reg + 16]
        div = soc.named(parent, "top_divs", 40)
        require(soc.refs[div + 16] == selector and soc.word(div + 24) == soc.word(div + 28) == 1,
                "Unexpected fixed clock ratio")
        if index == 76:
            require(soc.word(div) == 60, "Wrong source clock")
        mux = soc.named(selector, "top_muxes", 112)
        require(soc.word(mux + 36) + 0x10000000 == top and
                tuple(soc.data[mux + 80:mux + 83]) == (shift, width, shift + 7), "Unexpected mux")
        base = soc.pointer(mux + 16, ".rodata")
        count = soc.data[mux + 104]
        require(count == 1 << width, "Unexpected selector count")
        mask |= ((1 << width) - 1 | 128) << shift
        gates.append({"gate": gate, "id": index, "status": f"0x{status:08x}", "bit": bit,
                      "mux": selector, "shift": shift, "width": width, "gate_bit": shift + 7,
                      "parents": [soc.refs[base + i * 8] for i in range(count)]})
    result = {"build": "A055MUBUGDZB2", "top": f"0x{top:08x}", "mask": f"0x{mask:04x}", "gates": gates}
    check_source(result, SOURCE.read_text(encoding="utf-8"))
    return result


def check_source(report, source):
    offset = int(report["top"], 16) - 0x10000000
    mask = int(report["mask"], 16)
    require(f"MmioRead32 (A05_TOPCKGEN + 0x{offset:X}) & 0x{mask:04X}U" in source, "Wrong TOP mask or address")
    for gate in report["gates"]:
        offset = int(gate["status"], 16) - 0x10001000
        bit = gate["bit"]
        field = f"(MmioRead32 (A05_INFRACFG_AO + 0x{offset:X}) >> {bit}) & 1U"
        require(field in source, "Wrong status address or bit")


def decode_selectors(top, bits, report):
    require(not top & ~int(report["mask"], 16), "Unexpected bits outside the TOP mask")
    selectors = []
    for gate, bit in zip(report["gates"], bits, strict=True):
        selected = top >> gate["shift"] & ((1 << gate["width"]) - 1)
        selectors.append({
            "name": gate["mux"], "index": selected, "input": gate["parents"][selected],
            "mux_gate_bit": (top >> gate["gate_bit"]) & 1, "infra_gate_bit": int(bit),
        })
    return selectors


def decode_stop(lines, report):
    """Interpret a pre-command STOP. Do not turn selectors into frequencies."""
    rows = [" ".join(s.upper().split()) for s in lines if s.strip()]
    require(len(rows) == 4 and rows[0] == "A05 EMMC READ ONLY CHECKING HOST" and
            rows[1].startswith("STOP "), "Expected a four-line pre-command stop")
    config = re.fullmatch(r"CFG ([0-9A-F]{8}) MODE ([01]) CKPDN ([01]) RST ([01]) CKSTB ([01])", rows[2])
    clock = re.fullmatch(r"LAST ([0-9A-F]{8}) TOP ([0-9A-F]{4}) GATES ([01]{2}) SET ([01]) BACK ([01])", rows[3])
    require(config and clock, "Missing CFG or clock diagnostics")
    first, top = int(config[1], 16), int(clock[2], 16)
    require([int(b) for b in config.groups()[1:]] == [(first >> i) & 1 for i in (0, 1, 2, 7)],
            "CFG and the four decoded bits disagree")
    return {
        "input": "unverified panel transcript", "stop": rows[1][5:],
        "initial_cfg": config[1], "last_checked_cfg": clock[1],
        "output_requested": clock[4] == "1", "restore_confirmed": clock[5] == "1",
        "selectors": decode_selectors(top, clock[3], report),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--modules", type=Path, help="factory vendor ramdisk lib/modules directory")
    group.add_argument("--panel", type=Path, help="four-line pre-command STOP transcript, no ELF input needed")
    args = parser.parse_args()
    try:
        if args.modules:
            result = inspect_clocks(args.modules)
        else:
            report = json.loads((ROOT / "docs/results/msdc-clock-map.json").read_text(encoding="utf-8"))
            check_source(report, SOURCE.read_text(encoding="utf-8"))
            result = decode_stop(args.panel.read_text(encoding="utf-8-sig").splitlines(), report)
    except (OSError, ValueError, KeyError, ImportError, TypeError, IndexError, struct.error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
