"""Measure the A05 1+2+4 white bands without writing a picture or reading a phone."""

import argparse
import json
from pathlib import Path
from statistics import median

# Start-to-start distances in units of one DXE period. Each stage occupies
# 256 KiB. SEC has one period, MMU has two, and the DXE driver has four.
PERIODS = (4, 2, 2, 1, 1, 1)
THRESHOLD = 200
MIN_RUN = 4


def white_runs(column, top):
    """Report [first, past-last) Y coordinates. Ignore sub-4-pixel specks."""
    result = []
    start = None
    end = top
    for y, rgb in enumerate(column, top):
        end = y + 1
        if min(rgb) >= THRESHOLD:
            if start is None:
                start = y
        elif start is not None:
            if y - start >= MIN_RUN:
                result.append([start, y])
            start = None
    if start is not None and end - start >= MIN_RUN:
        result.append([start, end])
    return result


def check_column(runs, top, bottom):
    if len(runs) != 7:
        raise ValueError(f"Expected seven white runs, found {len(runs)}")
    previous = top
    for start, end in runs:
        if not previous < start < end < bottom or end - start < MIN_RUN:
            raise ValueError("Clipped, overlapping or invalid band")
        previous = end
    steps = [b[0] - a[0] for a, b in zip(runs, runs[1:])]
    pitch = median(d / weight for d, weight in zip(steps, PERIODS))
    if pitch < 2 * MIN_RUN:
        raise ValueError("Insufficient vertical resolution")
    if any(abs(d / (pitch * weight) - 1) > 0.12 for d, weight in zip(steps, PERIODS)):
        raise ValueError("Band spacing does not follow 4:2:2:1:1:1")
    # Allow light bleed and reflections in a photograph of a backlit panel.
    for (start, end), weight in zip(runs, (*PERIODS, 1)):
        if not 0.32 <= (end - start) / (pitch * weight) <= 0.72:
            raise ValueError("Unexpected white fraction of a period")
    return steps, pitch


def summary(samples, top, bottom):
    if len(samples) < 3 or any(a["x"] >= b["x"] for a, b in zip(samples, samples[1:])):
        raise ValueError("Choose at least three distinct columns in increasing order")
    checks = [check_column(s["runs"], top, bottom) for s in samples]
    pitches = [p for _, p in checks]
    if max(pitches) > 1.12 * min(pitches):
        raise ValueError("Inconsistent scale across columns")
    return {"band_groups": [1, 2, 4], "columns": len(samples),
            "median_start_distances_px": [median(row) for row in zip(*(s for s, _ in checks))]}


def measure(path, columns, top, bottom):
    # Pillow is only needed when the original, private photograph is available.
    from PIL import Image, ImageOps

    with Image.open(path) as original:
        if original.mode != "RGB":
            raise ValueError("Expected an RGB photograph")
        image = ImageOps.exif_transpose(original)
    if not 0 <= top < bottom <= image.height or any(x < 0 or x >= image.width for x in columns):
        raise ValueError("Sample region is outside the oriented photograph")
    pixels = image.load()
    samples = [{"x": x, "runs": white_runs((pixels[x, y] for y in range(top, bottom)), top)}
               for x in columns]
    return {"oriented_size_px": list(image.size), "y_range": [top, bottom],
            "min_rgb": THRESHOLD, "min_run_px": MIN_RUN, "samples": samples,
            "result": summary(samples, top, bottom)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("--columns", type=int, nargs="+", required=True)
    parser.add_argument("--rows", type=int, nargs=2, metavar=("TOP", "BOTTOM"), required=True)
    args = parser.parse_args()
    try:
        result = measure(args.photo, args.columns, *args.rows)
    except (OSError, ValueError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
