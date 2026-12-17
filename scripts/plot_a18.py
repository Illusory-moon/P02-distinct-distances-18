"""Verify and plot the 14-point distinct-squared-distance construction on {0..17}^2.

Reads out/18x18_solution.json, checks it, and writes
  figures/a18_14points.png        (main figure, 1800 px wide)
  figures/a18_distances_hist.png  (histogram of the 91 squared distances)

Dependency: Pillow only (no matplotlib needed).
    python -m pip install pillow
Run from anywhere:
    python problems/P02-distinct-distances-18/scripts/plot_a18.py
"""

from __future__ import annotations

import json
import sys
from itertools import combinations
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOLUTION = ROOT / "out" / "18x18_solution.json"
FIGURES = ROOT / "figures"

GRID = 18  # coordinates 0..17
TITLE = "a(18) = 14: 14 points in {0,...,17}^2, all 91 squared distances distinct"
SUPERSAMPLE = 3

# Coordinates for the 14 labels, offset (dx, dy) in final pixels from the dot centre.
# Hand-tuned so no two labels overlap (x grows right, y grows down).
LABEL_OFFSETS = {
    (0, 4): (54, -4),
    (0, 11): (54, -6),
    (1, 0): (54, 2),
    (2, 1): (54, -32),
    (6, 8): (-54, -32),
    (6, 13): (-54, -32),
    (10, 3): (54, 32),
    (12, 14): (54, -32),
    (14, 1): (-54, 32),
    (15, 17): (-54, 32),
    (17, 2): (-54, -32),
    (17, 8): (-54, -32),
    (17, 16): (-54, 32),
    (17, 17): (-54, -32),
}

# Piecewise-linear perceptual-ish colormap (purple -> blue -> teal -> green ->
# yellow -> orange -> red -> magenta).  Anchors are spread so that 91 evenly
# spaced samples give 91 distinct RGB colours.
CMAP_ANCHORS = [
    (0.00, (58, 24, 110)),
    (0.14, (38, 98, 196)),
    (0.30, (16, 168, 188)),
    (0.46, (44, 176, 96)),
    (0.62, (214, 196, 58)),
    (0.78, (240, 128, 40)),
    (0.92, (204, 40, 52)),
    (1.00, (120, 20, 78)),
]


def colormap(t: float) -> tuple[int, int, int]:
    t = min(max(t, 0.0), 1.0)
    for (t0, c0), (t1, c1) in zip(CMAP_ANCHORS, CMAP_ANCHORS[1:]):
        if t <= t1:
            f = (t - t0) / (t1 - t0)
            return tuple(round(a + (b - a) * f) for a, b in zip(c0, c1))
    return CMAP_ANCHORS[-1][1]


def load_and_verify(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    points = [tuple(p) for p in data["points"]]
    assert len(points) == 14, f"expected 14 points, got {len(points)}"
    assert len(set(points)) == len(points), "duplicate points"
    for x, y in points:
        assert 0 <= x < GRID and 0 <= y < GRID, f"point out of range: {(x, y)}"
    assert data.get("grid_size") == GRID

    pairs = list(combinations(range(len(points)), 2))
    assert len(pairs) == 91
    sq = [
        (points[i][0] - points[j][0]) ** 2 + (points[i][1] - points[j][1]) ** 2
        for i, j in pairs
    ]
    unique = sorted(set(sq))
    assert len(unique) == 91, f"collision: {len(unique)} distinct from {len(sq)} pairs"

    print(f"JSON: {path}")
    print(f"points ({len(points)}): {points}")
    print(f"all in {{0,...,{GRID - 1}}}^2: PASS")
    print(f"pairwise distinct points: PASS ({len(set(points))} distinct)")
    print(f"pairs C(14,2) = {len(pairs)}")
    print(f"distinct squared distances: {len(unique)} / {len(sq)}")
    print(f"squared distance range: min={unique[0]}, max={unique[-1]}")
    print("RESULT: PASS - construction is valid (91 squared distances all distinct)")
    return points, pairs, unique


def load_font(size: int, bold: bool = False):
    names = (
        ["segoeuib.ttf", "arialbd.ttf", "msyhbd.ttc"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "msyh.ttc"]
    )
    for name in names:
        try:
            return ImageFont.truetype(str(Path("C:/Windows/Fonts") / name), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


class Sheet:
    """Supersampled RGBA canvas with helpers that take final-pixel coordinates."""

    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.s = SUPERSAMPLE
        self.img = Image.new("RGBA", (width * self.s, height * self.s), (255, 255, 255, 255))
        self.draw = ImageDraw.Draw(self.img, "RGBA")

    def text(self, xy, text, size, fill=(20, 32, 48), bold=False, anchor="mm"):
        f = load_font(size * self.s, bold)
        self.draw.text((xy[0] * self.s, xy[1] * self.s), text, font=f, fill=fill, anchor=anchor)

    def font(self, size, bold=False):
        return load_font(size * self.s, bold)

    def line(self, pts, fill, width=1):
        self.draw.line(
            [(x * self.s, y * self.s) for x, y in pts],
            fill=fill,
            width=max(1, round(width * self.s)),
        )

    def save(self, path: Path):
        out = self.img.convert("RGB").resize((self.w, self.h), Image.LANCZOS)
        path.parent.mkdir(parents=True, exist_ok=True)
        out.save(path, "PNG", optimize=True)
        print(f"wrote {path} ({out.width}x{out.height})")


def draw_main(points, pairs, unique, path: Path):
    W, H = 1800, 1960
    plot = 1600  # square plot area -> equal aspect
    left, top = 100, 120
    lo, hi = -0.85, 17.85  # data units shown on both axes (same span => same scale)
    span = hi - lo
    scale = plot / span  # final pixels per data unit

    def P(x, y):
        return (left + (x - lo) * scale, top + (hi - y) * scale)

    rank = {d: i for i, d in enumerate(unique)}
    sheet = Sheet(W, H)
    d = sheet.draw
    s = sheet.s

    # Plot background + light grid at integer coordinates 0..17
    x0, y0 = P(lo, hi)
    x1, y1 = P(hi, lo)
    d.rectangle([x0 * s, y0 * s, x1 * s, y1 * s], fill=(252, 253, 255, 255))
    for k in range(GRID):
        gx, _ = P(k, 0)
        _, gy = P(0, k)
        sheet.line([(gx, top), (gx, top + plot)], (223, 229, 237), 1)
        sheet.line([(left, gy), (left + plot, gy)], (223, 229, 237), 1)

    # Ticks: small marks outside the square + labels 0..17
    for k in range(GRID):
        gx, _ = P(k, 0)
        _, gy = P(0, k)
        sheet.line([(gx, top + plot), (gx, top + plot + 6)], (120, 134, 150), 1)
        sheet.line([(left - 6, gy), (left, gy)], (120, 134, 150), 1)
        sheet.text((gx, top + plot + 21), str(k), 17, (86, 100, 116))
        sheet.text((left - 12, gy), str(k), 17, (86, 100, 116), anchor="rm")

    # The 91 pair segments, coloured by squared-distance rank (91 distinct colours)
    edge_layer = Image.new("RGBA", sheet.img.size, (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge_layer)
    for i, j in pairs:
        dist = (points[i][0] - points[j][0]) ** 2 + (points[i][1] - points[j][1]) ** 2
        r, g, b = colormap(rank[dist] / (len(unique) - 1))
        a = P(*points[i])
        c = P(*points[j])
        ed.line(
            [(a[0] * s, a[1] * s), (c[0] * s, c[1] * s)],
            fill=(r, g, b, 165),
            width=round(1.4 * s),
        )
    sheet.img = Image.alpha_composite(sheet.img, edge_layer)
    d = sheet.draw = ImageDraw.Draw(sheet.img, "RGBA")

    # Points and coordinate labels
    label_font = sheet.font(20, bold=True)
    for pt in points:
        cx, cy = P(*pt)
        # point (white halo ring + dark dot)
        r_out, r_in = 11, 8
        d.ellipse(
            [(cx - r_out) * s, (cy - r_out) * s, (cx + r_out) * s, (cy + r_out) * s],
            fill=(255, 255, 255, 255),
        )
        d.ellipse(
            [(cx - r_in) * s, (cy - r_in) * s, (cx + r_in) * s, (cy + r_in) * s],
            fill=(12, 34, 58, 255),
        )
        dx, dy = LABEL_OFFSETS[pt]
        tx, ty = cx + dx, cy + dy
        label = f"({pt[0]}, {pt[1]})"
        box = d.textbbox((tx * s, ty * s), label, font=label_font, anchor="mm")
        pad = 4 * s
        d.rounded_rectangle(
            [box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad],
            radius=5 * s,
            fill=(255, 255, 255, 215),
            outline=(190, 200, 212, 160),
            width=max(1, s // 2),
        )
        d.text((tx * s, ty * s), label, font=label_font, fill=(12, 34, 58, 255), anchor="mm")

    # Title
    sheet.text((W / 2, 58), TITLE, 31, (12, 34, 58), bold=True)

    # Footer: colormap legend + coordinate list
    fy = 1806
    sheet.text((100, fy), "color = squared distance (91 distinct values, 1 to 545)", 19, (60, 74, 90), anchor="lm")
    bar_x0, bar_x1, bar_y0, bar_y1 = 100, 700, fy + 20, fy + 38
    steps = (bar_x1 - bar_x0) * s
    for i in range(steps):
        r, g, b = colormap(i / (steps - 1))
        xx = bar_x0 * s + i
        d.line([(xx, bar_y0 * s), (xx, bar_y1 * s)], fill=(r, g, b, 255), width=1)
    sheet.text((bar_x0, bar_y1 + 18), "1", 17, (86, 100, 116))
    sheet.text((bar_x1, bar_y1 + 18), "545", 17, (86, 100, 116))
    d.rectangle(
        [bar_x0 * s, bar_y0 * s, bar_x1 * s, bar_y1 * s],
        outline=(210, 216, 224, 255),
        width=max(1, s // 2),
    )

    half = len(points) // 2
    line1 = "Points: " + ", ".join(f"({x},{y})" for x, y in points[:half])
    line2 = ", ".join(f"({x},{y})" for x, y in points[half:])
    sheet.text((100, 1904), line1, 19, (45, 58, 74), anchor="lm")
    sheet.text((100, 1936), line2, 19, (45, 58, 74), anchor="lm")

    sheet.save(path)


def draw_histogram(unique, path: Path):
    W, H = 1700, 620
    left, right, top, bottom = 105, 55, 115, 80
    pw, ph = W - left - right, H - top - bottom
    xmax, ymax = 560.0, 1.30

    def X(v):
        return left + v / xmax * pw

    def Y(v):
        return top + ph - v / ymax * ph

    rank = {d: i for i, d in enumerate(unique)}
    sheet = Sheet(W, H)
    d = sheet.draw
    s = sheet.s

    # grid + ticks
    for v in range(0, 551, 50):
        sheet.line([(X(v), top), (X(v), top + ph)], (228, 233, 240), 1)
        sheet.line([(X(v), top + ph), (X(v), top + ph + 6)], (120, 134, 150), 1)
        if v % 100 == 0:
            sheet.text((X(v), top + ph + 24), str(v), 17, (86, 100, 116))
    for v in (0, 0.5, 1.0):
        sheet.line([(left, Y(v)), (left + pw, Y(v))], (214, 220, 228), 1)
        sheet.line([(left - 6, Y(v)), (left, Y(v))], (120, 134, 150), 1)
        label = "0" if v == 0 else ("1" if v == 1 else "0.5")
        sheet.text((left - 12, Y(v)), label, 17, (86, 100, 116), anchor="rm")

    # 91 unit-height bars, one per distinct squared distance, same colours as main figure
    bar_w = 1.0 * pw / xmax  # one data unit
    for dist in unique:
        r, g, b = colormap(rank[dist] / (len(unique) - 1))
        xa, xb = X(dist - 0.5), X(dist + 0.5)
        d.rectangle(
            [xa * s, Y(1) * s, xb * s, Y(0) * s],
            fill=(r, g, b, 220),
        )

    # axes frame
    d.rectangle([left * s, top * s, (left + pw) * s, (top + ph) * s],
                outline=(120, 134, 150, 255), width=max(1, s // 2))

    sheet.text((W / 2, 44), "a(18) = 14: distribution of the 91 squared distances", 30,
               (12, 34, 58), bold=True)
    sheet.text((W / 2, 84),
               "all 91 values occur exactly once (every bar has height 1; min 1, max 545)",
               19, (60, 74, 90))
    sheet.text((W / 2, H - 22), "squared distance", 19, (45, 58, 74))
    sheet.text((22, top + ph / 2), "count", 19, (45, 58, 74))
    sheet.text((left + pw - 10, top + 26),
               "91 distinct values, multiplicity 1 each", 18, (60, 74, 90), anchor="rm")

    sheet.save(path)


def main():
    points, pairs, unique = load_and_verify(SOLUTION)
    FIGURES.mkdir(parents=True, exist_ok=True)
    draw_main(points, pairs, unique, FIGURES / "a18_14points.png")
    draw_histogram(unique, FIGURES / "a18_distances_hist.png")


if __name__ == "__main__":
    main()
