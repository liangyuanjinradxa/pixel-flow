#!/usr/bin/env python3
"""Pixelize all example images at multiple matrix sizes, with grid overlays."""
import sys, os, time
from pathlib import Path

PROJ = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJ))

from pixelizer import load_image, pixelize

EXAMPLES = str(PROJ / 'examples')
OUT = str(PROJ / 'examples' / 'output')
GRID_OUT = os.path.join(OUT, 'grid')
UPSCALED_OUT = os.path.join(OUT, 'upscaled')
MATRIX_SIZES = [(32, 32), (16, 16), (8, 8), (8, 16)]
PALETTE = 16
UPSCALE = 20  # pixels per matrix cell when upscaling

os.makedirs(OUT, exist_ok=True)
os.makedirs(GRID_OUT, exist_ok=True)
os.makedirs(UPSCALED_OUT, exist_ok=True)

jpgs = sorted(f for f in os.listdir(EXAMPLES) if f.endswith('.jpg'))
print(f"Processing {len(jpgs)} images × {len(MATRIX_SIZES)} matrices...\n")

for jpg in jpgs:
    base = jpg.replace('.jpg', '')
    img = load_image(os.path.join(EXAMPLES, jpg))
    print(f"  {base} ({img.shape[1]}×{img.shape[0]}):")

    for rows, cols in MATRIX_SIZES:
        t0 = time.time()
        r = pixelize(img, palette_size=PALETTE, matrix=(rows, cols))
        elapsed = time.time() - t0

        stem = f"{base}_k{PALETTE}_{rows}x{cols}"

        # Native 1:1 (existing behaviour)
        r.to_pil().save(os.path.join(OUT, f"{stem}.png"))

        # NEAREST upscaled (viewable at human scale)
        r.to_pil_upscaled(scale=UPSCALE).save(
            os.path.join(UPSCALED_OUT, f"{stem}_x{UPSCALE}.png")
        )

        # Grid overlay (matrix cell boundaries visible)
        r.to_pil_grid(scale=UPSCALE).save(
            os.path.join(GRID_OUT, f"{stem}_grid.png")
        )

        hex_row = r.to_hex_matrix()[0]
        preview = ' '.join(hex_row[:8]) + ('...' if len(hex_row) > 8 else '')
        print(f"    {rows:>2d}×{cols:<3d}  {elapsed:.2f}s  [{preview}]")

total = len(os.listdir(OUT)) + len(os.listdir(GRID_OUT)) + len(os.listdir(UPSCALED_OUT))
print(f"\nDone — {total} PNGs across native/ {OUT}, grid/ {GRID_OUT}, upscaled/ {UPSCALED_OUT}")
