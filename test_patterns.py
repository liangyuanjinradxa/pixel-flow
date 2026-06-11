#!/usr/bin/env python3
"""
Generate geometric pixel-art test patterns for LED matrix display.

Unlike landscape photos which lose all detail at 32×32,
these patterns are designed to look good at low resolution.
Every pattern gets saved with a grid overlay for matrix testing.

Usage:
    python3 test_patterns.py                  # all patterns, all sizes
    python3 test_patterns.py --size 32x32     # single matrix size
    python3 test_patterns.py --pattern bars   # single pattern type
"""
import sys, os, argparse
import numpy as np
from PIL import Image

sys.path.insert(0, '/vol1/projects/pixel-flow')

OUT_DIR = '/vol1/projects/pixel-flow/examples/test_patterns'
UPSCALE = 20  # pixels per matrix cell

os.makedirs(OUT_DIR, exist_ok=True)


def upscale_with_grid(pixels: np.ndarray, scale: int = UPSCALE,
                      grid_color=(60, 60, 60)) -> Image.Image:
    """NEAREST upscale + grid overlay. Same logic as PixelResult.to_pil_grid."""
    h, w = pixels.shape[:2]
    big_h, big_w = h * scale, w * scale
    big = np.repeat(np.repeat(pixels, scale, axis=0), scale, axis=1)

    grid_mask = np.zeros((big_h, big_w), dtype=bool)
    grid_mask[::scale, :] = True
    grid_mask[:, ::scale] = True

    gc = np.array(grid_color, dtype=np.uint8)
    big[grid_mask] = (
        (big[grid_mask].astype(np.uint16) + gc.astype(np.uint16)) // 2
    ).astype(np.uint8)

    return Image.fromarray(big)


def save(name: str, pixels: np.ndarray, out_dir: str = OUT_DIR):
    """Save 1:1 PNG + gridded PNG."""
    stem = os.path.join(out_dir, name)

    # Native 1:1
    Image.fromarray(pixels).save(f"{stem}.png")

    # Grid overlay
    upscale_with_grid(pixels).save(f"{stem}_grid.png")


# ── Pattern generators ──────────────────────────────────────

PAL = {
    # Retro pixel-art palette (PICO-8 inspired)
    'black':   (0, 0, 0),
    'dkgray':  (64, 64, 64),
    'gray':    (128, 128, 128),
    'white':   (240, 240, 240),
    'red':     (220, 50, 50),
    'orange':  (240, 150, 30),
    'yellow':  (255, 220, 50),
    'green':   (50, 200, 50),
    'blue':    (50, 50, 220),
    'indigo':  (90, 60, 180),
    'purple':  (170, 50, 200),
    'pink':    (250, 120, 180),
    'brown':   (140, 90, 50),
    'teal':    (40, 180, 180),
    'cream':   (255, 240, 210),
}


def _fill(pixels, color_name):
    pixels[:] = PAL[color_name]


def pattern_bars(rows, cols):
    """Horizontal color bars."""
    p = np.zeros((rows, cols, 3), dtype=np.uint8)
    colors = ['red', 'orange', 'yellow', 'green', 'blue', 'purple']
    for i in range(rows):
        ci = i * len(colors) // rows
        p[i, :] = PAL[colors[ci]]
    return p


def pattern_bars_v(rows, cols):
    """Vertical color bars."""
    p = np.zeros((rows, cols, 3), dtype=np.uint8)
    colors = ['red', 'orange', 'yellow', 'green', 'blue', 'purple']
    for j in range(cols):
        ci = j * len(colors) // cols
        p[:, j] = PAL[colors[ci]]
    return p


def pattern_checker(rows, cols):
    """Checkerboard."""
    p = np.zeros((rows, cols, 3), dtype=np.uint8)
    for i in range(rows):
        for j in range(cols):
            p[i, j] = PAL['white'] if (i + j) % 2 == 0 else PAL['dkgray']
    return p


def pattern_rainbow(rows, cols):
    """HSV rainbow sweep left→right."""
    p = np.zeros((rows, cols, 3), dtype=np.uint8)
    for j in range(cols):
        hue = j / cols
        # HSV→RGB simple conversion (saturation=max, value=max)
        h6 = hue * 6.0
        c = 255
        x = int(c * (1 - abs(h6 % 2 - 1)))
        if h6 < 1:
            r, g, b = c, x, 0
        elif h6 < 2:
            r, g, b = x, c, 0
        elif h6 < 3:
            r, g, b = 0, c, x
        elif h6 < 4:
            r, g, b = 0, x, c
        elif h6 < 5:
            r, g, b = x, 0, c
        else:
            r, g, b = c, 0, x
        p[:, j] = (r, g, b)
    return p


def pattern_gradient(rows, cols):
    """Diagonal gradient: top-left dark → bottom-right bright."""
    p = np.zeros((rows, cols, 3), dtype=np.uint8)
    for i in range(rows):
        for j in range(cols):
            t = (i + j) / (rows + cols - 2)
            v = int(40 + t * 200)
            p[i, j] = (v, v, v)
    return p


def pattern_crosshair(rows, cols):
    """Crosshair / reticle."""
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    mid_r, mid_c = rows // 2, cols // 2
    p[mid_r, :] = PAL['red']
    p[:, mid_c] = PAL['red']
    p[mid_r, mid_c] = PAL['white']
    # Outer border
    p[0, :] = PAL['dkgray']
    p[-1, :] = PAL['dkgray']
    p[:, 0] = PAL['dkgray']
    p[:, -1] = PAL['dkgray']
    return p


def pattern_concentric(rows, cols):
    """Concentric rectangles."""
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    colors = ['red', 'orange', 'yellow', 'green', 'blue', 'purple']
    for ring, color in enumerate(colors):
        r0, r1 = ring, rows - 1 - ring
        c0, c1 = ring, cols - 1 - ring
        if r0 > r1 or c0 > c1:
            break
        p[r0:r1+1, c0] = PAL[color]
        p[r0:r1+1, c1] = PAL[color]
        p[r0, c0:c1+1] = PAL[color]
        p[r1, c0:c1+1] = PAL[color]
    return p


def pattern_dots(rows, cols):
    """Scattered colored dots on dark background."""
    rng = np.random.RandomState(42)
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    dot_colors = ['red', 'green', 'blue', 'yellow', 'pink', 'teal', 'orange']
    n_dots = (rows * cols) // 4
    for _ in range(n_dots):
        i = rng.randint(0, rows)
        j = rng.randint(0, cols)
        p[i, j] = PAL[dot_colors[rng.randint(0, len(dot_colors))]]
    return p


def pattern_heart(rows, cols):
    """Heart shape (works best at 16×16 or larger)."""
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    cx, cy = cols / 2, rows * 0.35
    for i in range(rows):
        for j in range(cols):
            x = (j - cx) / (cols * 0.45)
            y = (i - cy) / (rows * 0.55)
            # Heart equation: (x² + y² - 1)³ - x²y³ <= 0
            if (x*x + y*y - 1)**3 - x*x * y*y*y <= 0:
                # Gradient from center: red → pink
                d = np.sqrt(x*x + y*y)
                if d < 0.3:
                    p[i, j] = PAL['white']
                elif d < 0.6:
                    p[i, j] = PAL['pink']
                else:
                    p[i, j] = PAL['red']
    return p


def pattern_star(rows, cols):
    """5-pointed star on dark background."""
    import math
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    cx, cy = cols / 2, rows / 2
    radius = min(cols, rows) * 0.4
    inner = radius * 0.38
    n_pts = 5
    for i in range(rows):
        for j in range(cols):
            dx, dy = j - cx, i - cy
            if dx*dx + dy*dy > radius*radius:
                continue
            # Point-in-polygon for star
            angle = math.atan2(dy, dx) + math.pi / 2
            wedge = (2 * math.pi) / n_pts
            # Map to single wedge
            a = angle % wedge
            r = math.sqrt(dx*dx + dy*dy)
            # Intersection of edge from inner to outer radius
            # at angle a within wedge
            half_wedge = wedge / 2
            if a > half_wedge:
                a = wedge - a
            # Edge goes from (0, inner) to (half_wedge, radius)
            # Linear interpolation: max_r at angle a
            max_r = inner + (radius - inner) * (a / half_wedge)
            if r <= max_r:
                p[i, j] = PAL['yellow']
    return p


def pattern_smile(rows, cols):
    """Simple smiley face (16×16+ recommended)."""
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    cx, cy = cols / 2, rows / 2
    r = min(cols, rows) * 0.42
    # Face circle
    for i in range(rows):
        for j in range(cols):
            d = np.sqrt((j - cx)**2 + (i - cy)**2)
            if d <= r:
                p[i, j] = PAL['yellow']
            if r - 1.5 <= d <= r:
                p[i, j] = PAL['brown']
    # Eyes
    eye_y = int(cy - r * 0.35)
    eye_r = max(2, int(r * 0.18))
    for ey, ex in [(int(cx - r * 0.35), eye_y), (int(cx + r * 0.35), eye_y)]:
        for i in range(max(0, ey-eye_r), min(rows, ey+eye_r+1)):
            for j in range(max(0, ex-eye_r), min(cols, ex+eye_r+1)):
                if (j-ex)**2 + (i-ey)**2 <= eye_r**2:
                    p[i, j] = PAL['black']
    # Mouth (arc)
    mouth_y = int(cy + r * 0.15)
    mouth_w = int(r * 0.5)
    for dx in range(-mouth_w, mouth_w + 1):
        j = int(cx + dx)
        arc_drop = int((dx / mouth_w)**2 * r * 0.3)
        for dy in range(arc_drop + 1):
            i = mouth_y + dy
            if 0 <= i < rows and 0 <= j < cols:
                p[i, j] = PAL['black']
    return p


def pattern_invader(rows, cols):
    """Space Invader alien sprite (requires ≥8 cols)."""
    p = np.full((rows, cols, 3), PAL['black'], dtype=np.uint8)
    # Classic invader: 11×8 pixel art, centered
    sprite = [
        "..x.....x..",
        "...x...x...",
        "..xxxxxxx..",
        ".xx.xxx.xx.",
        "xxxxxxxxxxx",
        "x.xxxxxxx.x",
        "x.x.....x.x",
        "...xx.xx...",
    ]
    # Scale sprite to fill matrix
    if cols >= 16 and rows >= 12:
        sw, sh = len(sprite[0]), len(sprite)
        ox = (cols - sw) // 2
        oy = (rows - sh) // 2
        for i, line in enumerate(sprite):
            for j, ch in enumerate(line):
                if 0 <= i+oy < rows and 0 <= j+ox < cols and ch == 'x':
                    p[i+oy, j+ox] = PAL['green']
    else:
        # Fallback: simple alien face
        mid_r, mid_c = rows // 2, cols // 2
        # Eyes
        p[mid_r-1, mid_c-1] = PAL['white']
        p[mid_r-1, mid_c+1] = PAL['white']
        # Antennae
        p[0, mid_c-2] = PAL['green']
        p[0, mid_c+2] = PAL['green']
        p[1, mid_c-2] = PAL['green']
        p[1, mid_c+2] = PAL['green']
        # Body
        for i in range(2, rows):
            for j in range(1, cols-1):
                if abs(j - mid_c) <= 3:
                    p[i, j] = PAL['green']
    return p


# ── Registry ────────────────────────────────────────────────

PATTERNS = {
    'bars':        ('Color bars (H)', pattern_bars),
    'bars_v':      ('Color bars (V)', pattern_bars_v),
    'checker':     ('Checkerboard', pattern_checker),
    'rainbow':     ('Rainbow sweep', pattern_rainbow),
    'gradient':    ('Diagonal gradient', pattern_gradient),
    'crosshair':   ('Crosshair', pattern_crosshair),
    'concentric':  ('Concentric rects', pattern_concentric),
    'dots':        ('Random dots', pattern_dots),
    'heart':       ('Heart shape', pattern_heart),
    'star':        ('Star shape', pattern_star),
    'smile':       ('Smiley face', pattern_smile),
    'invader':     ('Space Invader', pattern_invader),
}

MATRIX_SIZES = [(32, 32), (16, 16), (8, 8), (8, 16)]


def main():
    parser = argparse.ArgumentParser(description='Generate LED matrix test patterns')
    parser.add_argument('--size', help='Matrix size, e.g. 32x32 (default: all sizes)')
    parser.add_argument('--pattern', help='Pattern name (default: all patterns)')
    args = parser.parse_args()

    sizes = MATRIX_SIZES
    if args.size:
        r, c = map(int, args.size.split('x'))
        sizes = [(r, c)]

    names = list(PATTERNS.keys())
    if args.pattern:
        if args.pattern not in PATTERNS:
            print(f"Unknown pattern: {args.pattern}")
            print(f"Available: {', '.join(names)}")
            sys.exit(1)
        names = [args.pattern]

    print(f"Generating {len(names)} patterns × {len(sizes)} sizes...\n")

    for name in names:
        desc, fn = PATTERNS[name]
        for rows, cols in sizes:
            pixels = fn(rows, cols)
            stem = f"{name}_{rows}x{cols}"
            save(stem, pixels)
            print(f"  {stem}.png  ({desc})")

    pngs = [f for f in os.listdir(OUT_DIR) if f.endswith('.png')]
    print(f"\nDone — {len(pngs)} PNGs in {OUT_DIR}/")


if __name__ == '__main__':
    main()
