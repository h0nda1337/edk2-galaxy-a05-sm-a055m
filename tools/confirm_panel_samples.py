"""Check a manual DXE transcript against RGB samples, without modifying the photograph.

For mild bloom, compare all 40 glyphs at three thresholds. This is a
consistency check on a supplied calibration, not independent attestation.
The exact-mask reader used by earlier tests remains unchanged.
"""

from functools import lru_cache
from math import isfinite

from read_emmc_photo import panel_font, sampling_spans


@lru_cache
def templates():
    return {letter: tuple(row >> shift & 1 for row in glyph for shift in range(4, -1, -1))
            for glyph, letter in panel_font().items()}


def score(values, cutoff):
    """Cost is twice the intensity disagreement across the 35 cell centres."""
    deltas = [2 * (p - cutoff) + 1 for p in values]
    return sorted((sum(max(0, value if not lit else -value)
                       for value, lit in zip(deltas, pattern, strict=True)), char)
                  for char, pattern in templates().items())


def axis(span, name):
    values = span[name]
    if (not isinstance(values, list) or len(values) != 2 or
            any(type(x) not in (int, float) or not isfinite(x) for x in values)):
        raise ValueError("Invalid text axis")
    return values


def confirm(photo, grid, lines):
    from PIL import Image, ImageOps

    with Image.open(photo) as original:
        image = ImageOps.exif_transpose(original)
    if image.mode != "RGB" or list(image.size) != grid["oriented_size_px"]:
        raise ValueError("Unexpected photograph geometry")
    pixels = image.load()
    checked = 0
    margins, deviations = [], []
    for line, row in zip(lines, grid["rows"], strict=True):
        cutoff = row["min_rgb"]
        if type(cutoff) is not int or not 4 <= cutoff <= 252:
            raise ValueError("Invalid brightness cutoff")
        spans = sampling_spans(row["spans"])
        if sum(s["characters"] for s in spans) != len(line):
            raise ValueError("Different character count")
        error = 0
        minimum = 1 << 30
        letters = iter(line)
        for span in spans:
            x0, y0 = axis(span, "origin")
            dx, dy = axis(span, "column")
            sx, sy = axis(span, "row")
            if dx * sy - dy * sx < 1 or max(abs(v) for v in (dx, dy, sx, sy)) > 64:
                raise ValueError("Degenerate calibration")
            for char in range(span["characters"]):
                actual = next(letters)
                values = []
                for y in range(7):
                    for x in range(6 * char, 6 * char + 5):
                        u = round(x0 + dx * x + sx * y)
                        v = round(y0 + dy * x + sy * y)
                        if not (0 <= u < image.width and 0 <= v < image.height):
                            raise ValueError("Calibration outside image")
                        values.append(min(pixels[u, v]))
                for t in (cutoff - 3, cutoff, cutoff + 3):
                    first, other = score(values, t)[:2]
                    margin = other[0] - first[0]
                    if first[1] != actual or margin < 20:
                        raise ValueError(f"Ambiguous or mismatched glyph {checked}")
                    minimum = min(minimum, margin)
                bad = sum((p >= cutoff) != b for p, b in zip(values, templates()[actual], strict=True))
                if bad > 3:
                    raise ValueError(f"Too many uncertain cells in glyph {checked}")
                error += bad
                checked += 1
        margins.append(minimum)
        deviations.append(error)
    return dict(glyphs=checked, sampled_cells=checked * 35, cutoff_offsets=[-3, 0, 3],
                differing_cells_at_center_cutoff=deviations, minimum_score_gaps=margins)
