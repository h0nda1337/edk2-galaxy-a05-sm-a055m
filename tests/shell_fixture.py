"""The virtual scanout is supplied explicitly, with no assumed LK pixel layout."""

import subprocess

from check_phone_framebuffer import BASE, SIZE
from check_phone_services import put
from expanded_memory import prepare_lab

WIDTH = 720
HEIGHT = 1600
DISPLAY = f"/chosen/framebuffer@{BASE:x}"
INVALID = ("missing-screen", "wrong-format", "wrong-width", "wrong-height", "wrong-address",
           "short-stride", "unaligned-stride", "long-stride", "short-surface", "disabled-screen",
           "missing-marker", "bad-tag", "no-reservation")


def make_console(tree, case="native"):
    prepare_lab(tree, "unmarked-harness" if case == "missing-marker" else case)
    if case == "missing-screen":
        return None
    put(tree, "/chosen", "#address-cells", "2")
    put(tree, "/chosen", "#size-cells", "2")
    subprocess.run(["fdtput", "-c", tree, DISPLAY], check=True)
    put(tree, DISPLAY, "compatible", "simple-framebuffer", kind="s")
    put(tree, DISPLAY, "status", "disabled" if case == "disabled-screen" else "okay", kind="s")
    put(tree, DISPLAY, "format", "r5g6b5" if case == "wrong-format" else "x8r8g8b8", kind="s")
    stride = {"padded": 736 * 4, "short-stride": WIDTH * 4 - 4,
              "unaligned-stride": WIDTH * 4 + 1, "long-stride": SIZE}.get(case, WIDTH * 4)
    put(tree, DISPLAY, "width", f"{WIDTH - (case == 'wrong-width'):x}")
    put(tree, DISPLAY, "height", f"{HEIGHT - (case == 'wrong-height'):x}")
    put(tree, DISPLAY, "stride", f"{stride:x}")
    addr = BASE + (4096 if case == "wrong-address" else 0)
    length = min(stride * HEIGHT, SIZE) - (4 if case == "short-surface" else 0)
    put(tree, DISPLAY, "reg", "0", f"{addr:x}", "0", f"{length:x}")
    return stride
