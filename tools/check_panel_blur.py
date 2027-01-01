"""Check a blurred DXE photograph against the 5 x 7 firmware font.

A calibration and a manual transcript are supplied together. The transcript
is only compared AFTER every glyph is ranked. Never repair uncertain text
with the expected panel syntax. Requires Pillow only for reading the JPEG.
"""

from functools import lru_cache

from confirm_panel_samples import axis, templates
from read_emmc_photo import sampling_spans


# The same forward model across all rows, ignoring colour fringes. Each
# coordinate is in half cells. Include the dark border around each glyph.
POINTS = tuple((i / 2, j / 2) for j in range(-2, 15) for i in range(-1, 10))
SPREADS = ((43, 79), (40, 75), (46, 83), (40, 83), (46, 75))


@lru_cache
def models(horizontal, vertical):
    def predict(x, y, points):
        radius = min(((x-u)**2 / horizontal + (y-v)**2 / vertical
                      for u, v in points), default=1e9)
        return round(58 + 142 * max(0, min(1, (1.45 - 60 * radius) / 1.12)))

    result = {}
    for char, mask in templates().items():
        lit = [(i % 5, i // 5) for i, bit in enumerate(mask) if bit]
        result[char] = tuple(predict(x, y, lit) for x, y in POINTS)
    return result


def samples(image, span):
    pixels = image.load()
    x0, y0 = axis(span, "origin")
    dx, dy = axis(span, "column")
    sx, sy = axis(span, "row")
    if dx * sy - dy * sx < 1 or max(map(abs, (dx, dy, sx, sy))) > 64:
        raise ValueError("Invalid glyph geometry")
    for pos in range(span["characters"]):
        centres = [(round(x0 + (6*pos + x)*dx + sx*y),
                    round(y0 + (6*pos + x)*dy + sy*y)) for x, y in POINTS]
        if not all(2 <= u < image.width-2 and 2 <= v < image.height-2 for u, v in centres):
            raise ValueError("Glyph outside photograph")
        # Give all candidates exactly the same 25 possible translations.
        yield [[min(pixels[u+i, v+j]) for u, v in centres]
               for j in range(-2, 3) for i in range(-2, 3)]


def identify(candidates):
    guesses, margins, errors = set(), [], []
    for spread in SPREADS:
        def distance(pattern):
            return min(sum((a-b)**2 for a, b in zip(shifted, pattern, strict=True))
                       for shifted in candidates)

        (cost, char), (second, _) = sorted(
            (distance(pattern), c) for c, pattern in models(*spread).items())[:2]
        guesses.add(char)
        margins.append(second - cost)
        errors.append(cost)
    if len(guesses) != 1 or min(margins) < 10000 or max(errors) > len(POINTS)*60**2:
        raise ValueError("Ambiguous, weak or inconsistent glyph")
    return guesses.pop(), min(margins), max(errors)


def check(photo, grid, lines):
    from PIL import Image, ImageOps

    with Image.open(photo) as raw:
        image = ImageOps.exif_transpose(raw)
    if image.mode != "RGB" or list(image.size) != grid["oriented_size_px"]:
        raise ValueError("Unexpected photograph geometry")
    if not 1 <= len(lines) <= 4:
        raise ValueError("Unexpected line count")
    margins, errors = [], []
    for spans, text in zip(grid["rows"], lines, strict=True):
        glyphs = [identify(points) for span in sampling_spans(spans) for points in samples(image, span)]
        if "".join(item[0] for item in glyphs) != text:
            raise ValueError("Transcript mismatch")
        margins.append(min(item[1] for item in glyphs))
        errors.append(max(item[2] for item in glyphs))
    return dict(glyphs=sum(map(len, lines)), samples_per_translation=len(POINTS),
                translations=25, candidates=len(templates()), spread_models=len(SPREADS),
                minimum_score_gaps=margins, maximum_squared_errors=errors)
