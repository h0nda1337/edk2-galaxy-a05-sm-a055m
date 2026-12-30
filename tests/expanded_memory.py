"""Build and independently evaluate the expanded A05 memory map in QEMU."""

import struct
import subprocess

HARNESS = "/reserved-memory/a05-qemu-harness"
HIGH = "/reserved-memory/a05-test-high"
PASS = ("high-reservations", "reserve-map")
FAIL = ("missing-harness", "disabled-harness", "wrong-harness", "unmarked-harness",
        "ram-below-machine", "ram-above-machine")
GUARDS = {"high-reservations": (0x111228000, 0x11122BFFC),
          "reserve-map": (0x122220000, 0x122222FFC)}
SHAPES = {
    "mblocks": None,
    "ranks": "0 40000000 0 80000000 0 c0000000 0 80000000".split(),
    "contiguous": "0 40000000 1 0".split(),
}


def add_ram_shape(parser):
    parser.add_argument("--ram-shape", choices=tuple(SHAPES), default="mblocks",
                        help="LK mblocks, two 2 GiB DRAM ranks, or one 4 GiB range")


def select_shape(tree, shape, fd, dtb):
    """The live /memory/reg bytes are unknown. Exercise equivalent encodings."""
    cells = SHAPES[shape]
    if not cells:
        return
    before = expected_map(tree, fd, dtb)
    subprocess.run(["fdtput", "-tx", tree, "/memory", "reg", *cells], check=True)
    after = expected_map(tree, fd, dtb)

    def usable(ranges):
        return [(a, b) for a, b, reserved in ranges if not reserved]

    if (usable(before) != usable(after) or
            sum(b - a for a, b, _ in before) != 3807629312 or
            sum(b - a for a, b, _ in after) != 4 << 30):
        raise ValueError("Representing physical DRAM changed usable RAM or lost an LK reservation")


def prepare_lab(tree, case):
    def put(node, name, *values, kind="x"):
        subprocess.run(["fdtput", "-t", kind, tree, node, name, *values], check=True)

    if case == "missing-harness":
        return
    subprocess.run(["fdtput", "-c", tree, HARNESS], check=True)
    put(HARNESS, "reg", "0", "40000000", "0", "80000", "0", "407ff000", "0",
        "1000" if case == "wrong-harness" else "2000")
    if case != "unmarked-harness":
        put(HARNESS, "a05,expanded-ram-test")
    if case == "disabled-harness":
        put(HARNESS, "status", "disabled", kind="s")
    elif case in ("ram-below-machine", "ram-above-machine"):
        extra = ("0", "3ffff000") if case == "ram-below-machine" else ("1", "40000000")
        put("/memory", "reg", "0", "4e000000", "0", "20000000", *extra, "0", "1000")
    elif case == "high-reservations":
        # Two unaligned, overlapping ranges touch four whole pages.
        subprocess.run(["fdtput", "-c", tree, HIGH], check=True)
        put(HIGH, "reg", "1", "11228003", "0", "2701", "1", "11229f51", "0", "1c32")
        put(HIGH, "no-map")
    elif case == "reserve-map":
        data = bytearray(tree.read_bytes())
        total, nodes, strings, start = struct.unpack_from(">4I", data, 4)
        if not 40 <= start < nodes < strings <= total == len(data):
            raise ValueError("Unexpected layout of the reference DTB")
        data[start:start] = struct.pack(">QQ", 0x122220005, 0x2111)
        struct.pack_into(">3I", data, 4, total + 16, nodes + 16, strings + 16)
        tree.write_bytes(data)


def combine(records):
    result = []
    for start, end, reserved in sorted(records):
        if start >= end or (result and start < result[-1][1]):
            raise ValueError("Invalid or overlapping RAM descriptors")
        if result and result[-1][1:] == (start, reserved):
            start = result.pop()[0]
        result.append((start, end, reserved))
    return result


def expected_map(tree, fd_address, dtb_address):
    """Subtract rounded exclusions from the handoff using interval cuts."""
    def get(node, name, kind="x"):
        return subprocess.check_output(
            ["fdtget", "-t", kind, "-d", "", tree, node, name], text=True,
        ).split()

    def cells(node, name):
        return [int(c, 16) for c in get(node, name)]

    def ranges(node):
        raw = cells(node, "reg")
        if len(raw) % 4:
            raise ValueError(f"Invalid reg length in {node}")
        for i in range(0, len(raw), 4):
            a, b, c, d = raw[i:i + 4]
            if c or d:
                yield (a << 32) + b, (c << 32) + d

    data = tree.read_bytes()
    total, _, _, offset = struct.unpack_from(">4I", data, 4)
    excluded = [(fd_address, 0x300000), (dtb_address, total)]
    while True:
        address, length = struct.unpack_from(">QQ", data, offset)
        if not address and not length:
            break
        if length:
            excluded.append((address, length))
        offset += 16
    children = subprocess.check_output(["fdtget", "-l", tree, "/reserved-memory"], text=True)
    for child in children.split():
        node = "/reserved-memory/" + child
        if get(node, "status", "s") in ([], ["ok"], ["okay"]):
            excluded.extend(ranges(node))

    def initrd(which):
        value = cells("/chosen", "linux,initrd-" + which)
        return int.from_bytes(b"".join(c.to_bytes(4, "big") for c in value), "big")

    start, end = initrd("start"), initrd("end")
    if end > start:
        excluded.append((start, end - start))
    holes = [(a & ~4095, (a + n + 4095) & ~4095) for a, n in excluded]
    expected = []
    for base, size in ranges("/memory"):
        cuts = {base, base + size}
        cuts.update(x for pair in holes for x in pair if base < x < base + size)
        bounds = sorted(cuts)
        for lo, hi in zip(bounds, bounds[1:]):
            expected.append((lo, hi, any(a <= lo < b for a, b in holes)))
    return combine(expected)
