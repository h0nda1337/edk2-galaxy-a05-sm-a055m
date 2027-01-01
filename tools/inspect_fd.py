"""Inspect only the native A05 Image/PI layout produced by GalaxyA05.fdf."""

import argparse
from dataclasses import dataclass
import hashlib
import lzma
from pathlib import Path
import struct
from uuid import UUID

FD_SIZE = 0x300000
FV_OFFSET = 0x80000
FFS2 = UUID("8C8CE578-8A3D-4F1C-9935-896185C32DD3")
SEC = UUID("AB7E6932-3B55-40F2-BEAA-6D38CDC84B74")
FV_IMAGE = UUID("5A45E59A-5863-493D-8CFD-BB44469306FC")
LZMA = UUID("EE4E5898-3914-4259-9D6E-DC7BD79403CF")
DXE_VOLUME = UUID("A9C4BEEF-8670-4B9D-99C9-E0FCA5D26909")
# Keep this list independent of the FDF. An additional driver is a profile change.
MINIMAL = {
    "DxeCore": "d6a2cb7f-6a18-4e2f-b43b-9920a733700a",
    "PcdDxe": "80cf7257-87ab-47f9-a3fe-d50b76d89541",
    "DevicePathDxe": "9b680fce-ad6b-4f3a-b60b-f59899003443",
    "ArmCpuDxe": "b8d9777e-d72a-451f-9bdb-bafb52a68415",
    "SecurityStubDxe": "f80697e9-7fd6-4665-8646-88e33ef71dfc",
    "A05Dxe": "56a9c7b0-cbf5-4d2b-ab37-fb62e0fe86b8",
}
EMMC_READ = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_READ["A05EmmcDxe"] = "a5da9bea-4fa5-44c6-b343-83378f4aafd7"
EMMC_DMA = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_DMA["A05EmmcDmaDxe"] = "58fb949e-93ee-449f-87b6-16408c89012c"
EMMC_CLOCK = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_CLOCK["A05EmmcClockDxe"] = "37b44693-8c96-41bb-a252-02da44eac2f8"
EMMC_GPT = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_GPT["A05EmmcGptDxe"] = "c2c3fd3f-4d42-4948-b600-9a10a794a91c"
EMMC_VERIFY = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_VERIFY["A05EmmcVerifyDxe"] = "923105dd-33d6-45b6-a34f-1dad3ef12aa3"
EMMC_CRC = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_CRC["A05EmmcCrcDxe"] = "e2202cd0-1890-422a-82d8-d8c318c629b8"
EMMC_SYSTEM = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_SYSTEM["A05EmmcSystemDxe"] = "4b793e6f-bab3-42e3-aa62-7ac5c771194a"
EMMC_OVERLAP = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_OVERLAP["A05EmmcOverlapDxe"] = "d08c0c46-7b12-40bb-b63a-cbe9f259f9e3"
EMMC_PLL = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_PLL["A05EmmcPllDxe"] = "1f50c38b-866d-4b30-a3d1-d17a9b27cdf1"
EMMC_TAIL = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_TAIL["A05EmmcTailDxe"] = "9b58c88d-4b55-4489-964f-3c68a5a5feb3"
QEMU_CROSSCHECK = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
QEMU_CROSSCHECK["A05CrosscheckDxe"] = "79e1f071-3a42-458c-a991-5e7d241d6a21"
QEMU_SCSI = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
QEMU_SCSI["A05ScsiProbeDxe"] = "cdb92f69-d601-4fde-adbb-73294ab1fe8d"
EMMC_RESCAN = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_RESCAN["A05EmmcRescanDxe"] = "618243ec-1291-498a-a3d4-200d78ba48fb"
EMMC_REOPEN = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_REOPEN["A05EmmcReopenDxe"] = "897277ae-63a0-4034-acee-9644acb588d5"
EMMC_OBSERVE = {key: value for key, value in MINIMAL.items() if key != "A05Dxe"}
EMMC_OBSERVE["A05EmmcObserveDxe"] = "2d21720d-ce38-4d0f-8d87-4340c690d1a6"
SERVICES = {
    "RuntimeDxe": "b601f8c4-43b7-4784-95b1-f4226cb40cee",
    "VariableRuntimeDxe": "cbd2e4d5-7068-4ff5-b462-9822b4ad8d60",
    "CapsuleRuntimeDxe": "42857f0a-13f2-4b21-8a23-53d3f714b840",
    "MonotonicCounterRuntimeDxe": "ad608272-d07f-4964-801e-7bd3b7888652",
    "ResetSystemRuntimeDxe": "4b28e4c7-ff36-4e10-93cf-a82159e777c5",
    "RealTimeClock": "b336f62d-4135-4a55-ae4e-4971bbf0885d",
    "Metronome": "c8339973-a563-4561-b858-d8476f9defc4",
    "ArmGicDxe": "de371f7c-dec4-4d21-adf1-593abcc15882",
    "ArmTimerDxe": "49ea041e-6752-42ca-b0b1-7344fe2546b7",
    "WatchdogTimer": "f099d67f-71ae-4c36-b2a3-dceb0eb2b7d8",
    "A05Bds": "afde6019-0cd6-4cbe-b600-496b90148939",
    "A05SelfTest": "4be23f64-5504-42b3-8dd6-6490b42efca5",
}


CONSOLE = {
    "EnglishDxe": "cd3bafb6-50fb-4fe8-8e4e-ab74d2c1a600",
    "HiiDatabase": "348c4d62-bfbd-4882-9ece-c80bb1c4783b",
    "ConSplitterDxe": "408edcec-cf6d-477c-a5a8-b4844e3de281",
    "GraphicsConsoleDxe": "cccb0c28-4b24-11d5-9a5a-0090273fc14d",
    "SerialDxe": "9a5163e7-5c29-453f-825c-837a46a81e15",
    "TerminalDxe": "9e863906-a40f-4875-977f-5b93ff237fc6",
    "A05Gop": "e1706c0a-640f-43d1-8dc2-f413149be2e5",
}

LINUX = {
    "FdtClientDxe": "9a871b00-1c16-4f61-8d2c-93b6654b5ad6",
    "QemuKernelLoaderFsDxe": "806040ca-dad9-4978-a3b4-2d2ab0c8a48f",
}
SHELL = {
    "FvSimpleFileSystem": "907125c0-a5f1-11e3-a3fe-a3198b49350c",
    "A05Handoff": "c9217e55-360c-47f1-9031-aa8b3a6badf7",
    "Shell": "7c04a583-9e3e-4f1c-ad65-e05268d0b4d1",
}


@dataclass(frozen=True)
class Firmware:
    profile: str
    sec_entry: int
    modules: tuple[str, ...]
    sha256: str


def require(condition, message):
    if not condition:
        raise ValueError(message)


def guid(data, start=0):
    return UUID(bytes_le=data[start:start + 16])


def sections(data, base=0):
    pos = 0
    while pos < len(data):
        require(pos + 4 <= len(data), "Short PI section header")
        size = int.from_bytes(data[pos:pos + 3], "little")
        end = pos + size
        require(4 <= size < 0xffffff and end <= len(data), "Invalid PI section size")
        yield data[pos + 3], base + pos + 4, data[pos + 4:end]
        pos = (end + 3) & ~3


def files(volume, inner=False):
    require(len(volume) >= 120 and volume[40:44] == b"_FVH" and guid(volume, 16) == FFS2,
            "Expected an FFS2 firmware volume")
    require(struct.unpack_from("<Q", volume, 32)[0] == len(volume), "FV size mismatch")
    length, _, ext, reserved, revision = struct.unpack_from("<HHHBB", volume, 48)
    require((length, ext, reserved, revision) == (72, 96 if inner else 0, 0, 2),
            "Unexpected FV header layout")
    require(not sum(struct.unpack_from("<36H", volume)) % 65536, "FV header checksum mismatch")
    blocks, block_size, terminator = struct.unpack_from("<IIQ", volume, 56)
    require(blocks * block_size == len(volume) and block_size == (64 if inner else 4096)
            and not terminator, "Unexpected FV block map")
    if inner:
        require(guid(volume, ext) == DXE_VOLUME and struct.unpack_from("<I", volume, ext + 16)[0] == 20,
                "Unknown embedded DXE volume")
    pos = length
    while pos + 24 <= len(volume) and volume[pos:pos + 24] != b"\xff" * 24:
        header = volume[pos:pos + 24]
        size = int.from_bytes(header[20:23], "little")
        end = pos + size
        require(header[23] == 0xf8 and header[17] == 0xaa and header[19] in (0, 0x28)
                and (sum(header) - header[17] - header[23]) % 256 == 0,
                "FFS header or checksum mismatch")
        require(24 <= size < 0xffffff and end <= len(volume), "Invalid FFS length")
        if header[18] == 0xf0:
            require(pos == 72 and end == (116 if inner else 0xfe8), "Unexpected FFS padding")
        else:
            yield guid(header), header[18], list(sections(volume[pos + 24:end], pos + 24))
        pos = (end + 7) & ~7
        require(volume[end:pos] == b"\xff" * (pos - end), "Invalid FFS alignment padding")
    require(volume[pos:] == b"\xff" * (len(volume) - pos), "Trailing data in FV")


def check_entry(volume, parts):
    require([tag for tag, _, _ in parts] == [0x19, 0x12], "Expected SEC TE after alignment")
    _, offset, te = parts[1]
    require(len(te) >= 80 and te[:4] == b"VZd\xaa", "Expected ARM64 TE image")
    count, subsystem, stripped, entry, _, image_base = struct.unpack_from("<BBHIIQ", te, 4)
    require(count and 40 + count * 40 <= len(te) and subsystem == 11 and stripped >= 40,
            "Unexpected TE header")
    start = offset + 40 - stripped
    require(image_base == FV_OFFSET + start, "Wrong SEC linked base")
    insn, = struct.unpack_from("<I", volume)
    require(insn >> 26 == 5 and (insn & 0x03ffffff) * 4 == start + entry,
            "FV branch misses TE entry")
    require(te[40:46] == b".text\0", "Missing SEC text section")
    virtual, size, raw = struct.unpack_from("<III", te, 52)
    require(raw == virtual and raw <= entry < raw + size and start + raw + size <= offset + len(te)
            and struct.unpack_from("<I", te, 76)[0] & 0x20000000, "SEC entry outside executable section")
    return FV_OFFSET + start + entry


def unpack_dxe(parts):
    require(len(parts) == 1 and parts[0][0] == 2, "Expected guided DXE section")
    section = parts[0][2]
    require(len(section) > 33 and guid(section) == LZMA
            and struct.unpack_from("<HH", section, 16) == (24, 1), "Expected PI LZMA section")
    limit = 8 << 20
    size, = struct.unpack_from("<Q", section, 25)
    require(0 < size <= limit, "DXE expansion outside the A05 profile")
    try:
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=64 << 20)
        data = decoder.decompress(section[20:], max_length=size + 1)
    except lzma.LZMAError as error:
        raise ValueError("Corrupt DXE compression") from error
    require(decoder.eof and not decoder.unused_data and len(data) == size,
            "Truncated or trailing LZMA data")
    nested = list(sections(data))
    require([tag for tag, _, _ in nested] == [0x19, 0x17], "Expected an aligned DXE FV")
    return nested[1][2]


def check_modules(volume, expected):
    names = []
    for file_id, kind, parts in files(volume, inner=True):
        tags = [tag for tag, _, _ in parts]
        require(tags.count(0x10) == 1 and tags.count(0x15) == 1 and
                set(tags) <= {0x10, 0x13, 0x15, 0x19}, "Unexpected executable section")
        name = parts[tags.index(0x15)][2].decode("utf-16le").removesuffix("\0")
        expected_kind = {"DxeCore": 5, "A05SelfTest": 9, "A05Handoff": 9, "Shell": 9}.get(name, 7)
        require(expected.get(name) == str(file_id) and kind == expected_kind,
                f"Unexpected module or type for {name!r}")
        image = parts[tags.index(0x10)][2]
        require(len(image) >= 64 and image[:2] == b"MZ", f"Missing {name} DOS header")
        pe, = struct.unpack_from("<I", image, 60)
        require(image[pe:pe + 6] == b"PE\0\0d\xaa" and image[pe + 24:pe + 26] == b"\x0b\x02",
                f"{name} is not ARM64 PE32+")
        names.append(name)
    require(names == list(expected), "Missing, duplicate or reordered DXE modules")
    return tuple(names)


def inspect_fd(image):
    require(len(image) == FD_SIZE, "Unexpected A05 FD size")
    start = struct.pack("<II6Q4sI", 0x10000001, 0x1401ffff, FV_OFFSET, FD_SIZE,
                        0, 0, 0, 0, b"ARM\x64", 0)
    require(image[:64] == start, "Invalid Linux arm64 entry or header")
    require(image[64:69] == b"A05P\x01", "Missing A05 profile identifier")
    services, level, uart = image[69:72]
    require((services in range(19) or services in (0x40, 0x41)) and uart in (0, 1) and level <= 2 and
            (not level or (services == 1 and not uart)) and not (services >= 2 and uart),
            "Invalid profile combination")
    require(image[72:FV_OFFSET] == b"\xff" * (FV_OFFSET - 72), "Unexpected code before FV")
    profile = f"qemu-el{level}" if level else ("board" if services else "minimal")
    if services >= 2:
        profile = {2: "qemu-ram", 3: "qemu-shell", 4: "qemu-linux", 5: "qemu-ramboot",
                   6: "emmc-read", 7: "emmc-dma", 8: "emmc-clock", 9: "emmc-gpt",
                   10: "emmc-verify", 11: "emmc-crc", 12: "emmc-system", 13: "qemu-overlap",
                   14: "emmc-observe", 15: "emmc-pll", 16: "emmc-reopen", 17: "emmc-tail",
                   18: "emmc-rescan", 0x40: "qemu-scsi", 0x41: "qemu-crosscheck"}[services]
    if uart:
        profile += "-uart"
    volume = image[FV_OFFSET:]
    outer = list(files(volume))
    require([(key, kind) for key, kind, _ in outer] == [(SEC, 3), (FV_IMAGE, 11)],
            "Unexpected SEC volume contents")
    entry = check_entry(volume, outer[0][2])
    expected = MINIMAL | SERVICES if services else MINIMAL
    if services == 6:
        expected = EMMC_READ
    elif services == 7:
        expected = EMMC_DMA
    elif services == 8:
        expected = EMMC_CLOCK
    elif services == 9:
        expected = EMMC_GPT
    elif services == 10:
        expected = EMMC_VERIFY
    elif services == 11:
        expected = EMMC_CRC
    elif services == 12:
        expected = EMMC_SYSTEM
    elif services == 13:
        expected = EMMC_OVERLAP
    elif services == 14:
        expected = EMMC_OBSERVE
    elif services == 15:
        expected = EMMC_PLL
    elif services == 16:
        expected = EMMC_REOPEN
    elif services == 17:
        expected = EMMC_TAIL
    elif services == 18:
        expected = EMMC_RESCAN
    elif services == 0x40:
        expected = QEMU_SCSI
    elif services == 0x41:
        expected = QEMU_CROSSCHECK
    if services in (3, 4, 5):
        expected = expected | CONSOLE | (SHELL if services == 3 else LINUX)
        if services == 5:
            del expected["QemuKernelLoaderFsDxe"]
    modules = check_modules(unpack_dxe(outer[1][2]), expected)
    return Firmware(profile, entry, modules, hashlib.sha256(image).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    args = parser.parse_args()
    try:
        result = inspect_fd(args.firmware.read_bytes())
    except ValueError as error:
        parser.error(str(error))
    print(f"Profile {result.profile}, SEC at FD+{result.sec_entry:#x}, SHA-256 {result.sha256}")
    print("DXE modules", ", ".join(result.modules))


if __name__ == "__main__":
    main()
