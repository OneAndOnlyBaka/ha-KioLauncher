# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws brand/icon.png: the four tiles of the launcher's own icon. Needs Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw

BACKGROUND = "#1B2330"
TILES = [
    ((31, 36, 61, 54), "#5AC8FA"), ((63, 36, 77, 54), "#FFB340"), ((31, 58, 45, 74), "#7BE495"), ((47, 58, 77, 74), "#E8ECF2"),
]
LEFT, TOP, SIDE, SCALE = 24, 25, 60, 32

image = Image.new("RGBA", (SIDE * SCALE, SIDE * SCALE))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((0, 0, SIDE * SCALE - 1, SIDE * SCALE - 1), 13 * SCALE, fill=BACKGROUND)
for (x0, y0, x1, y1), color in TILES:
    box = tuple((value - start) * SCALE for value, start in zip((x0, y0, x1, y1), (LEFT, TOP, LEFT, TOP), strict=True))
    draw.rounded_rectangle(box, 3 * SCALE, fill=color)
folder = Path(__file__).parent.parent / "custom_components/kiolauncher/brand"
for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
    image.resize((size, size), Image.Resampling.LANCZOS).save(folder / name, optimize=True)
