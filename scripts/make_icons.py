"""Generate PWA icons into app/static/icons/.

Run:  .venv/bin/python scripts/make_icons.py

Design: emerald gradient background with a white progress-ring motif
(matches the in-app goal rings). All icons are full-bleed squares; the
maskable variant keeps content inside the 80% safe zone.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
TOP = (52, 211, 153)    # emerald-400
BOTTOM = (5, 150, 105)  # emerald-600
WHITE = (255, 255, 255)


def _gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(size - 1, 1)
        img.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    return img.resize((size, size), Image.BILINEAR)


def make(size: int) -> Image.Image:
    hi = size * 2  # draw at 2x, downscale for smooth edges
    img = _gradient(hi).convert("RGB")
    d = ImageDraw.Draw(img)
    c = hi / 2
    r = hi * 0.29          # ring radius
    stroke = round(hi * 0.085)

    # Ring with a 60-degree gap centered at the bottom (sweep 300 degrees).
    d.arc([c - r, c - r, c + r, c + r], start=120, end=420,
          fill=WHITE, width=stroke)
    # Round caps at both arc ends (angles 120 and 60 degrees).
    for ang in (120, 60):
        x = c + r * math.cos(math.radians(ang))
        y = c + r * math.sin(math.radians(ang))
        d.ellipse([x - stroke / 2, y - stroke / 2, x + stroke / 2, y + stroke / 2],
                  fill=WHITE)
    # Center dot.
    dr = hi * 0.055
    d.ellipse([c - dr, c - dr, c + dr, c + dr], fill=WHITE)

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = {
        "icon-192.png": 192,
        "icon-512.png": 512,
        "icon-maskable-512.png": 512,
        "apple-touch-icon.png": 180,
    }
    for name, size in targets.items():
        make(size).save(OUT / name, "PNG")
        print(f"wrote {OUT / name} ({size}x{size})")


if __name__ == "__main__":
    main()