"""Estimate the inherited row pitch using the steps in the physical DXE bands.

The camera framing is specific to the first private photo. This is evidence
for selecting a diagnostic pitch, not a general-purpose display detector.
"""

import argparse
import json
from pathlib import Path
from statistics import median

# The white/black transitions occur after this many 32-bit words.
# Ignore the notch-covered first falling edge and the last edge at the bezel.
BOUNDARIES = [65536 + i * 16384 for i in range(4)] + [131072 + i * 8192 for i in range(7)]
AT_LEFT = [462, 511, 551, 598, 639, 666, 684, 711, 728, 755, 772]
VISIBLE = 720
THRESHOLD = 195


def find_step(pixels, ref_y, rising):
    edges = {}
    for x in range(680, 2100):
        expected = int(ref_y + (x - 756) * 0.016)
        candidates = []
        for y in range(expected - 10, expected + 11):
            a, b = min(pixels[x, y - 1]), min(pixels[x, y])
            if (b >= THRESHOLD) != (a >= THRESHOLD) and (b > a) == rising:
                candidates.append(y - 1 + (THRESHOLD - a) / (b - a))
        if candidates:
            edges[x] = min(candidates, key=lambda e: abs(e - expected))

    def level(x):
        values = [edges[i] for i in range(x - 7, x + 8) if i in edges]
        return median(values) if len(values) >= 10 else None

    # Search the entire visible interval, independently of any pitch guess.
    jumps = []
    for x in range(699, 2076, 3):
        left, right = level(x - 9), level(x + 9)
        if left is not None and right is not None:
            jumps.append((right - left - 18 * 0.016, x))
    if not jumps or min(jumps)[0] > -1.4:
        raise ValueError(f"No distinct one-row step near y={ref_y}")
    return min(jumps)[1]


def predict(position, pitch):
    # Approximate panel edges in the oriented photo. Width increases toward
    # the bottom of the bands. A wrap in invisible padding is not observable.
    if not 0 <= position < len(BOUNDARIES) or pitch < VISIBLE:
        raise ValueError("Invalid boundary or row pitch")
    col = BOUNDARIES[position] % pitch
    if col >= VISIBLE:
        return None
    left = 640 - (position + 1) * 0.7
    right = 2126 + (position + 1) * 1.3
    return round(left + col * (right - left) / VISIBLE)


def analyze(observed):
    if len(observed) != len(BOUNDARIES) or any(not 699 <= x < 2076 for x in observed):
        raise ValueError("Expected all eleven visible steps")
    results = []
    for pitch in range(720, 801):
        predicted = [predict(i, pitch) for i in range(len(observed))]
        errors = [abs(a - b) if b is not None else 1500 for a, b in zip(observed, predicted)]
        results.append({"pitch_pixels": pitch, "within_20px": sum(e <= 20 for e in errors),
                        "median_error_px": median(errors), "max_error_px": max(errors)})
    results.sort(key=lambda s: (-s["within_20px"], s["median_error_px"]))
    if results[0]["within_20px"] != len(BOUNDARIES) or results[1]["within_20px"] == len(BOUNDARIES):
        raise ValueError("Pitch is inconclusive")
    return {"word_boundaries": BOUNDARIES, "observed_x_px": observed,
            "candidates_px": [720, 800], "best": results[0], "runner_up": results[1],
            "unpadded": next(item for item in results if item["pitch_pixels"] == 720)}


def main():
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    args = parser.parse_args()
    with Image.open(args.photo) as original:
        photo = ImageOps.exif_transpose(original)
    if photo.mode != "RGB" or photo.size != (3024, 4032):
        parser.error("Expected the original oriented SM-A055M photograph")
    pixels = photo.load()
    observed = [find_step(pixels, y, i % 2 == 0) for i, y in enumerate(AT_LEFT)]
    print(json.dumps(analyze(observed), indent=2))


if __name__ == "__main__":
    main()
