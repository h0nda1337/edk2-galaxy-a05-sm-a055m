"""Sample the 5x7 DXE text in a private photograph. No phone or network access."""

import argparse
import json
from pathlib import Path
import re

SCREEN = Path(__file__).resolve().parents[1] / "A05Pkg/Drivers/A05Dxe/Screen.c"


def panel_font():
    source = SCREEN.read_text(encoding="utf-8")
    letters = re.search(r'Letters\[\] = "([^"]+)"', source)[1]
    glyphs = [tuple(map(int, row.split(","))) for row in re.findall(r"\{(\d+(?:,\d+){6})\}", source)]
    if len(set(glyphs)) != len(letters) or any(max(row) > 31 for row in glyphs):
        raise ValueError("Invalid DXE font")
    return dict(zip(glyphs, letters, strict=True))


def decode_cells(samples):
    font = panel_font()
    lines = []
    for masks in samples:
        if not 1 <= len(masks) <= 58:
            raise ValueError("Check the number of characters")
        line = ""
        for mask in masks:
            if not re.fullmatch("[0-7][0-9a-f]{8}", mask):
                raise ValueError("Expected 35 sampled bits")
            glyph = tuple((int(mask, 16) >> shift) & 31 for shift in range(30, -1, -5))
            if glyph not in font:
                raise ValueError(f"Unknown glyph at row {len(lines)}, column {len(line)}")
            line += font[glyph]
        lines.append(line)
    return lines


def read_lines(path):
    """Use the sampled glyphs as a consistency check whenever they are included."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() != ".json":
        return text.splitlines()
    data = json.loads(text)
    lines = data["lines"]
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ValueError("Expected a panel transcript")
    if "cells" in data and lines != decode_cells(data["cells"]):
        raise ValueError("Transcript differs from sampled glyphs")
    return lines


def sampling_spans(row):
    """Retain the original grid or use two adjacent spans for lens curvature."""
    spans = row if isinstance(row, list) else [row]
    if not 1 <= len(spans) <= 2:
        raise ValueError("Expected one or two spans per line")
    lengths = [span["characters"] for span in spans]
    if any(type(n) is not int or n < 1 for n in lengths) or sum(lengths) > 58:
        raise ValueError("Invalid line length")
    return spans


def measure(path, grid):
    from PIL import Image, ImageOps

    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original)
    if image.mode != "RGB" or list(image.size) != grid["oriented_size_px"]:
        raise ValueError("Expected an RGB photograph matching the grid size")
    pixels = image.load()
    threshold = grid["min_rgb"]
    if not 0 < threshold < 255 or not 1 <= len(grid["rows"]) <= 4:
        raise ValueError("Invalid grid")
    samples = []
    # Coordinates are the centres of the cells, starting at the upper left.
    # A character advances by six cells including the inter-character gap.
    for row in grid["rows"]:
        masks = []
        for span in sampling_spans(row):
            x0, y0 = span["origin"]
            dx, dy = span["column"]
            sx, sy = span["row"]
            if not (dx >= 1 and sy >= 1 and dx * sy > sx * dy):
                raise ValueError("Invalid sampling dimensions")
            for char in range(span["characters"]):
                mask = 0
                for y in range(7):
                    for x in range(6 * char, 6 * char + 5):
                        u, v = round(x0 + dx * x + sx * y), round(y0 + dy * x + sy * y)
                        if not (0 <= u < image.width and 0 <= v < image.height):
                            raise ValueError("Sampling outside the photograph")
                        mask = (mask << 1) | int(min(pixels[u, v]) >= threshold)
                masks.append(f"{mask:09x}")
        samples.append(masks)
    return {"grid": grid, "cells": samples, "lines": decode_cells(samples)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("calibration", type=Path, help="JSON object with grid only or a previous result")
    args = parser.parse_args()
    try:
        spec = json.loads(args.calibration.read_text(encoding="utf-8"))
        print(json.dumps(measure(args.photo, spec["grid"]), indent=2))
    except (ImportError, OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
