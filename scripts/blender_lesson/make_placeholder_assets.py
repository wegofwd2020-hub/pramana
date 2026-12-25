"""Generate the lesson pictures: two portraits and an office background.

Flat illustrations drawn in code, so a lesson can be rendered before commissioned
artwork exists. Replace them with your own PNGs, keeping the same file names.
The portraits are square; the background is 16:9. Nothing here depends on the
renderer.

Everything is drawn at 2x and downsampled, which gives the flat shapes clean
anti-aliased edges without hand-tuning every coordinate.

Usage::

    python -m scripts.blender_lesson.make_placeholder_assets examples/assets/us-sox-0003

Requires Pillow (``pip install pillow``). Only this generator needs it, not the renderer.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

PORTRAIT_PX = 512
BACKGROUND_SIZE = (1920, 1080)
#: Draw at 2x then downsample for smooth edges.
SUPERSAMPLE = 2

SKIN = (226, 190, 160)
SKIN_SHADE = (208, 170, 140)
BLUSH = (232, 176, 158)
FEATURE = (60, 45, 40)
EYE_WHITE = (250, 250, 250)
IRIS = (74, 52, 38)
SHIRT_WHITE = (244, 244, 246)


def _canvas(
    width: int, height: int, bg: tuple[int, int, int]
) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (width * SUPERSAMPLE, height * SUPERSAMPLE), bg)
    return img, ImageDraw.Draw(img)


def _finish(img: Image.Image, path: Path, size: tuple[int, int]) -> None:
    img.resize(size, Image.Resampling.LANCZOS).save(path)


def _s(*values: int) -> list[int]:
    return [v * SUPERSAMPLE for v in values]


def make_portrait(
    path: Path,
    *,
    hair: tuple[int, int, int],
    hair_shade: tuple[int, int, int],
    shirt: tuple[int, int, int],
    jacket: tuple[int, int, int] | None,
    tie: tuple[int, int, int] | None,
    hairstyle: str,
) -> None:
    """A head-and-shoulders figure: backdrop, clothes, face, hair."""
    p = PORTRAIT_PX
    img, d = _canvas(p, p, (232, 236, 242))
    # Soft halo behind the head keeps the portrait from looking flat.
    d.ellipse(_s(70, 40, 442, 412), fill=(240, 243, 248))

    # Torso: jacket or shirt, depending on the cast member.
    body_top = 346
    d.rounded_rectangle(_s(56, body_top, 456, p + 40), radius=76, fill=jacket or shirt)
    # Shoulders get a subtle darker edge on the left for depth.
    if jacket is not None:
        darker = tuple(int(c * 0.85) for c in jacket)
        d.rounded_rectangle(_s(56, body_top, 150, p + 40), radius=76, fill=darker)

    # Shirt V and collar under the chin.
    collar = (jacket is not None and SHIRT_WHITE) or shirt
    d.polygon(_s(206, body_top, 256, body_top + 74, 306, body_top), fill=collar)
    if jacket is not None:
        # Lapels over the shirt.
        lapel_shade = tuple(int(c * 0.9) for c in jacket)
        d.polygon(
            _s(176, body_top, 256, body_top + 86, 226, body_top + 150, 150, body_top + 30),
            fill=jacket,
        )
        d.polygon(
            _s(336, body_top, 256, body_top + 86, 286, body_top + 150, 362, body_top + 30),
            fill=lapel_shade,
        )

    # Tie: knot plus tapered blade.
    if tie is not None:
        d.polygon(_s(256, body_top + 40, 234, body_top + 70, 278, body_top + 70), fill=tie)
        d.polygon(
            _s(
                234,
                body_top + 70,
                278,
                body_top + 70,
                292,
                body_top + 170,
                256,
                body_top + 196,
                220,
                body_top + 170,
            ),
            fill=tie,
        )
        darker_tie = tuple(int(c * 0.8) for c in tie)
        d.polygon(
            _s(256, body_top + 70, 278, body_top + 70, 292, body_top + 170, 256, body_top + 196),
            fill=darker_tie,
        )

    # Neck with a shadow under the chin.
    d.rectangle(_s(224, 268, 288, 360), fill=SKIN)
    d.ellipse(_s(216, 300, 296, 372), fill=SKIN_SHADE)

    # Ears.
    d.ellipse(_s(146, 176, 178, 244), fill=SKIN)
    d.ellipse(_s(334, 176, 366, 244), fill=SKIN)

    # Head: wide skull, tapered chin.
    d.ellipse(_s(154, 84, 358, 316), fill=SKIN)
    d.ellipse(_s(176, 200, 336, 330), fill=SKIN)

    # Hair: a cap plus style-specific sweeps.
    if hairstyle == "side-part":
        d.pieslice(_s(148, 66, 364, 246), 180, 360, fill=hair)
        d.polygon(_s(150, 168, 210, 96, 300, 82, 356, 130, 340, 150, 250, 118, 186, 150), fill=hair)
        # Sideburns.
        d.rectangle(_s(150, 150, 178, 230), fill=hair)
        d.rectangle(_s(334, 150, 362, 230), fill=hair_shade)
        # Sweep of hair catching the light along the part.
        d.polygon(_s(226, 96, 296, 84, 330, 116, 300, 124, 250, 110), fill=hair_shade)
    else:  # short crop with a fringe
        d.pieslice(_s(148, 70, 364, 240), 180, 360, fill=hair)
        d.polygon(
            _s(152, 160, 176, 104, 268, 78, 350, 122, 358, 168, 330, 132, 244, 118, 180, 152),
            fill=hair,
        )
        d.rectangle(_s(152, 150, 180, 224), fill=hair)
        d.rectangle(_s(332, 150, 360, 224), fill=hair_shade)
        # Fringe highlight.
        d.polygon(_s(180, 118, 268, 92, 336, 128, 300, 134, 236, 116), fill=hair_shade)

    # Brows.
    d.arc(_s(192, 168, 240, 196), 200, 340, fill=FEATURE, width=8)
    d.arc(_s(272, 168, 320, 196), 200, 340, fill=FEATURE, width=8)

    # Eyes: white, iris, pupil, catchlight.
    for cx in (216, 296):
        d.ellipse(_s(cx - 20, 204, cx + 20, 236), fill=EYE_WHITE)
        d.ellipse(_s(cx - 11, 209, cx + 11, 231), fill=IRIS)
        d.ellipse(_s(cx - 4, 214, cx + 4, 222), fill=FEATURE)
        d.ellipse(_s(cx + 1, 211, cx + 7, 217), fill=(255, 255, 255))

    # Nose and mouth.
    d.arc(_s(238, 226, 278, 274), 10, 120, fill=SKIN_SHADE, width=6)
    d.arc(_s(224, 246, 288, 296), 25, 155, fill=FEATURE, width=6)
    # Cheeks.
    d.ellipse(_s(186, 250, 226, 282), fill=BLUSH)
    d.ellipse(_s(286, 250, 326, 282), fill=BLUSH)

    _finish(img, path, (p, p))


def make_office(path: Path) -> None:
    """A calm office: window with sky, desk with monitor, plant, wall details."""
    width, height = BACKGROUND_SIZE
    img, d = _canvas(width, height, (236, 232, 224))
    floor_y = 760

    # Floor with plank lines and a baseboard.
    d.rectangle(_s(0, floor_y, width, height), fill=(203, 192, 176))
    d.rectangle(_s(0, floor_y, width, floor_y + 26), fill=(224, 219, 209))
    for x in range(0, width, 160):
        d.line(_s(x, floor_y + 26, x - 40, height), fill=(190, 179, 163), width=3)
    d.line(_s(0, floor_y + 150, width, floor_y + 150), fill=(190, 179, 163), width=3)

    # Window: gradient sky, clouds, white frame.
    wx0, wy0, wx1, wy1 = 130, 130, 700, 600
    steps = 24
    for i in range(steps):
        t = i / (steps - 1)
        r = int(160 + (224 - 160) * t)
        g = int(200 + (236 - 200) * t)
        b = int(238 + (246 - 238) * t)
        y0 = wy0 + int((wy1 - wy0) * i / steps)
        y1 = wy0 + int((wy1 - wy0) * (i + 1) / steps)
        d.rectangle(_s(wx0, y0, wx1, y1 + 1), fill=(r, g, b))
    for cx, cy, scale in ((230, 230, 1.0), (430, 190, 0.7), (560, 300, 0.85)):
        rx, ry = int(70 * scale), int(30 * scale)
        d.ellipse(_s(cx - rx, cy - ry, cx + rx, cy + ry), fill=(252, 253, 255))
        d.ellipse(_s(cx - rx + 40, cy - ry + 14, cx + rx + 44, cy + ry + 16), fill=(252, 253, 255))
        d.ellipse(_s(cx - rx - 36, cy - ry + 16, cx + rx - 40, cy + ry + 18), fill=(252, 253, 255))
    d.rectangle(_s(wx0, wy0, wx1, wy1), outline=(250, 250, 250), width=16)
    mid_x, mid_y = (wx0 + wx1) // 2, (wy0 + wy1) // 2
    d.line(_s(mid_x, wy0, mid_x, wy1), fill=(250, 250, 250), width=12)
    d.line(_s(wx0, mid_y, wx1, mid_y), fill=(250, 250, 250), width=12)
    # Sill + a small city silhouette at the bottom of the glass.
    for bx, bw, bh in (
        (wx0 + 20, 70, 90),
        (wx0 + 110, 50, 130),
        (wx0 + 180, 90, 70),
        (wx0 + 300, 60, 150),
        (wx0 + 390, 80, 100),
        (wx0 + 490, 60, 120),
    ):
        d.rectangle(_s(bx, wy1 - bh, bx + bw, wy1), fill=(176, 196, 214))
    d.rectangle(_s(wx0 - 24, wy1, wx1 + 24, wy1 + 30), fill=(244, 244, 244))

    # Wall art: a framed abstract print.
    d.rectangle(_s(880, 170, 1130, 400), fill=(250, 248, 244), outline=(120, 100, 80), width=10)
    d.ellipse(_s(930, 220, 1030, 320), fill=(214, 150, 120))
    d.rectangle(_s(1030, 300, 1090, 360), fill=(140, 168, 190))

    # Wall clock.
    d.ellipse(_s(1230, 150, 1370, 290), fill=(250, 250, 250), outline=(70, 70, 76), width=10)
    d.line(_s(1300, 220, 1300, 176), fill=(70, 70, 76), width=8)
    d.line(_s(1300, 220, 1336, 236), fill=(70, 70, 76), width=8)

    # Shelf with books.
    d.rectangle(_s(1470, 350, 1870, 374), fill=(150, 116, 82))
    book_colors = [
        (176, 84, 74),
        (86, 116, 150),
        (206, 176, 108),
        (108, 140, 110),
        (150, 116, 82),
        (120, 96, 140),
    ]
    bx = 1500
    for i, color in enumerate(book_colors):
        bh = 110 + (i % 3) * 24
        d.rectangle(_s(bx, 350 - bh, bx + 46, 350), fill=color)
        bx += 52

    # Desk: top, apron, legs.
    d.rounded_rectangle(_s(240, 640, 1180, 686), radius=14, fill=(146, 106, 68))
    d.rectangle(_s(240, 686, 1180, 706), fill=(120, 85, 55))
    for lx in (286, 1120):
        d.rectangle(_s(lx, 706, lx + 34, floor_y + 60), fill=(110, 78, 50))

    # Monitor with a simple dashboard on screen.
    d.rectangle(_s(600, 380, 1010, 606), fill=(36, 40, 48))
    d.rectangle(_s(624, 404, 986, 574), fill=(58, 84, 110))
    for i, bh in enumerate((40, 74, 56, 96, 66)):
        bx0 = 664 + i * 64
        d.rectangle(_s(bx0, 546 - bh, bx0 + 40, 546), fill=(128, 176, 214))
    d.line(_s(664, 546, 944, 546), fill=(180, 206, 228), width=5)
    d.rectangle(_s(782, 606, 830, 640), fill=(48, 52, 60))
    d.rectangle(_s(736, 640, 876, 656), fill=(56, 60, 68))

    # Keyboard and mouse, resting on the desk surface (top edge at y=640).
    d.rounded_rectangle(_s(430, 604, 720, 638), radius=10, fill=(228, 228, 232))
    for row in range(2):
        for key in range(8):
            kx = 446 + key * 34
            ky = 610 + row * 15
            d.rectangle(_s(kx, ky, kx + 24, ky + 10), fill=(204, 204, 210))
    d.ellipse(_s(920, 606, 972, 644), fill=(228, 228, 232))
    d.line(_s(946, 612, 946, 630), fill=(204, 204, 210), width=4)

    # Mug with steam.
    d.rounded_rectangle(_s(330, 590, 400, 654), radius=10, fill=(214, 138, 106))
    d.arc(_s(392, 602, 434, 644), 270, 90, fill=(214, 138, 106), width=10)
    for sx in (350, 374):
        d.arc(_s(sx, 546, sx + 24, 584), 120, 300, fill=(226, 222, 216), width=6)

    # Chair back peeking behind the desk.
    d.rounded_rectangle(_s(940, 540, 1150, 760), radius=44, fill=(78, 84, 96))
    d.rectangle(_s(1026, 760, 1064, 900), fill=(60, 64, 74))

    # Plant: pot, stems, layered leaves.
    d.polygon(_s(1420, 880, 1660, 880, 1620, 1040, 1460, 1040), fill=(178, 118, 84))
    d.rectangle(_s(1404, 852, 1676, 892), fill=(194, 134, 98))
    for stem in ((1540, 860, 1500, 640), (1540, 860, 1600, 660), (1540, 860, 1544, 600)):
        d.line(_s(*stem), fill=(78, 128, 88), width=12)
    for lx, ly, rx, ry, color in (
        (1440, 620, 1540, 720, (86, 150, 96)),
        (1540, 560, 1650, 668, (104, 168, 110)),
        (1480, 700, 1560, 780, (74, 138, 86)),
        (1560, 690, 1660, 776, (94, 158, 102)),
        (1500, 540, 1590, 618, (112, 176, 118)),
    ):
        d.ellipse(_s(lx, ly, rx, ry), fill=color)

    # A rug anchors the desk area.
    d.ellipse(_s(360, 940, 1240, 1160), fill=(216, 206, 190))
    d.ellipse(_s(440, 976, 1160, 1124), fill=(226, 218, 204))

    _finish(img, path, BACKGROUND_SIZE)


def generate(out_dir: Path) -> list[Path]:
    """Write the three lesson pictures into ``out_dir`` and return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manager = out_dir / "manager.png"
    intern = out_dir / "intern.png"
    office = out_dir / "office.png"
    make_portrait(
        manager,
        hair=(156, 156, 162),
        hair_shade=(132, 132, 140),
        shirt=(244, 244, 246),
        jacket=(38, 50, 82),
        tie=(150, 34, 40),
        hairstyle="side-part",
    )
    make_portrait(
        intern,
        hair=(78, 54, 38),
        hair_shade=(64, 44, 30),
        shirt=(188, 214, 236),
        jacket=None,
        tie=None,
        hairstyle="crop",
    )
    make_office(office)
    return [manager, intern, office]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate lesson pictures.")
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    for path in generate(args.out_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
