"""Build a tiny standalone newc archive without creating device nodes on the host."""

import hashlib
import json
from pathlib import Path
import stat
import subprocess

SOURCE = Path(__file__).resolve().parent / "fixtures" / "linux-init.c"
CONTROL = json.loads((SOURCE.parents[2] / "sources.lock.json").read_text(encoding="utf-8"))["debian_control"]
DEBIAN = CONTROL["release"]


def prepare_debian(directory, kernel):
    with kernel.open("rb") as src:
        data = src.read(40 << 20)
    if hashlib.sha256(data).hexdigest() != CONTROL["sha256"]:
        raise ValueError(f"Expected the verified Debian {DEBIAN} netboot kernel")
    image = directory / "Image"
    image.write_bytes(data)
    return image, build_initrd(directory)


def build_initrd(directory):
    archive = bytearray()
    inode = 0

    def append(data):
        archive.extend(data)
        archive.extend(bytes(-len(archive) % 4))

    def entry(path, mode, data=b"", major=0, minor=0):
        nonlocal inode
        inode += 1
        name = path.encode("ascii") + b"\0"
        fields = (inode, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data),
                  0, 0, major, minor, len(name), 0)
        append(b"070701" + b"".join(b"%08x" % x for x in fields) + name)
        append(data)

    program = directory / "init"
    subprocess.run(["aarch64-linux-gnu-gcc", "-Os", "-static", "-s", "-Wall", "-Wextra", "-Werror",
                    "-o", program, SOURCE], check=True)
    for name in ("dev", "proc", "sys"):
        entry(name, stat.S_IFDIR | 0o755)
    entry("dev/console", stat.S_IFCHR | 0o600, major=5, minor=1)
    entry("dev/ttyAMA0", stat.S_IFCHR | 0o600, major=204, minor=64)
    entry("dev/tty1", stat.S_IFCHR | 0o600, major=4, minor=1)
    entry("dev/fb0", stat.S_IFCHR | 0o600, major=29, minor=0)
    entry("dev/null", stat.S_IFCHR | 0o666, major=1, minor=3)
    entry("init", stat.S_IFREG | 0o755, program.read_bytes())
    entry("TRAILER!!!", 0)
    archive.extend(bytes(-len(archive) % 512))
    output = directory / "initramfs.cpio"
    output.write_bytes(archive)
    return output
