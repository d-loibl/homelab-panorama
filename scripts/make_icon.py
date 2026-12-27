"""Erzeugt icon.png (512x512) fuer Community Applications.

Aufruf:  uv run --with pillow scripts/make_icon.py
Die Farben sind dieselben Gruppenfarben wie in config.yaml.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SIZE = 512
SS = 2  # Supersampling fuer weiche Kanten
W = SIZE * SS

COLORS = ["#ff4d6d", "#4aa3ff", "#3ddc97", "#b06bff", "#ffb238", "#00d4d4"]


def main() -> None:
    img = Image.new("RGBA", (W, W), "#0b1022")
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    # Zentraler Glow hinter dem Host-Knoten.
    cx, cy = W / 2, W / 2
    for radius, alpha in ((int(W * 0.42), 40), (int(W * 0.30), 55), (int(W * 0.20), 70)):
        gd.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(74, 163, 255, alpha),
        )
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.08))
    img.alpha_composite(glow)

    draw = ImageDraw.Draw(img, "RGBA")

    # Zwei gekippte Orbit-Ringe.
    for angle, box_scale, color, width in (
        (24, 0.80, (0, 230, 220, 215), 13),
        (-32, 0.58, (201, 162, 255, 210), 11),
    ):
        ring = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        half = W * 0.5 * box_scale
        thick = width * SS
        rd.ellipse((cx - half, cy - half * 0.42, cx + half, cy + half * 0.42),
                   outline=color, width=thick)
        ring = ring.rotate(angle, resample=Image.BICUBIC, center=(cx, cy))
        img.alpha_composite(ring)

    # Knoten: Host in der Mitte, Container auf den Ringen.
    def node(x: float, y: float, r: float, color: tuple[int, int, int, int]) -> None:
        halo = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        rr = r * 2.2
        hd.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(*color[:3], 90))
        halo = halo.filter(ImageFilter.GaussianBlur(r * 0.9))
        img.alpha_composite(halo)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
        draw.ellipse((x - r * 0.45, y - r * 0.45, x + r * 0.45, y + r * 0.45),
                     fill=(255, 255, 255, 235))

    node(cx, cy, W * 0.095, (74, 163, 255, 255))
    ring_nodes = [
        (-0.40, -0.06, 0), (0.34, 0.10, 1),
        (-0.20, 0.16, 2), (0.20, -0.22, 3),
        (0.00, 0.26, 4), (0.08, -0.30, 5),
    ]
    for fx, fy, ci in ring_nodes:
        x = cx + fx * W * 0.92
        y = cy + fy * W * 0.92
        rgb = tuple(int(COLORS[ci][i : i + 2], 16) for i in (1, 3, 5))
        node(x, y, W * 0.050, (*rgb, 255))

    out = img.resize((SIZE, SIZE), Image.LANCZOS)
    out.save(ROOT / "icon.png", optimize=True)
    print(f"wrote {ROOT / 'icon.png'} ({out.size[0]}x{out.size[1]})")


if __name__ == "__main__":
    main()
