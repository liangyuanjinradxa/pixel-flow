#!/usr/bin/env python3
"""
Self-test: pixelize a real photo at multiple matrix sizes,
save output images + hex matrices, and verify correctness.
"""

import sys
import os
import time
import numpy as np
from pathlib import Path

# Ensure we can import pixelizer from the project root
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pixelizer import Pixelizer, load_image

OUT_DIR = Path(__file__).resolve().parent / "output"
TEST_IMAGE = os.environ.get(
    "PIXELFLOW_TEST_IMAGE",
    "/vol1/1000/Photos/MobileBackup/Xiaomi 23127PN0CC/2026/5/MVIMG_20260507_184525.jpg",
)

MATRIX_SIZES = [
    (32, 32),
    (16, 16),
    (8, 8),
    (8, 16),
    (16, 8),
    (13, 7),
    (64, 16),
    (1, 32),
]

PALETTE_SIZES = [8, 16]

# ──────────────────────────────────────────────

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("Pixelizer Self-Test")
    print("=" * 60)
    print(f"Test image: {TEST_IMAGE}")
    print(f"Output dir: {OUT_DIR}")

    # ── load ──
    print("\n[1/3] Loading image ...")
    t0 = time.time()
    img = load_image(TEST_IMAGE)
    t_load = time.time() - t0
    print(f"  Shape: {img.shape}  dtype: {img.dtype}  ({t_load:.2f}s)")

    total = 0
    passed = 0

    # ── process all combinations ──
    print(f"\n[2/3] Processing {len(MATRIX_SIZES)}×{len(PALETTE_SIZES)} = {len(MATRIX_SIZES)*len(PALETTE_SIZES)} combinations ...\n")
    for cols, rows in MATRIX_SIZES:
        for k in PALETTE_SIZES:
            total += 1
            label = f"K={k:>3d}  matrix=({rows:>2d}×{cols:>2d})"
            t0 = time.time()

            try:
                px = Pixelizer(palette_size=k, matrix=(rows, cols), seed=42)
                result = px.process(img)
                elapsed = time.time() - t0

                # ── save PNG ──
                fname = f"pixel_k{k}_{rows}x{cols}.png"
                result.to_pil().save(str(OUT_DIR / fname))

                # ── save hex matrix ──
                hex_mat = result.to_hex_matrix()
                txt_fname = fname.replace(".png", ".txt")
                with open(OUT_DIR / txt_fname, "w") as f:
                    f.write(f"# K={k}  matrix={rows}×{cols}\n")
                    for row in hex_mat:
                        f.write(" ".join(row) + "\n")

                # ── verify ──
                ok = True
                checks = []

                # shape
                if result.shape != (rows, cols):
                    ok = False
                    checks.append(f"SHAPE: expected ({rows},{cols}), got {result.shape}")

                # palette size
                if result.palette_size != k:
                    ok = False
                    checks.append(f"PALETTE: expected {k}, got {result.palette_size}")

                # every pixel in palette
                palette_set = {tuple(c) for c in result.palette}
                for y in range(rows):
                    for x in range(cols):
                        if tuple(result.pixels[y, x]) not in palette_set:
                            ok = False
                            checks.append(f"ORPHAN at ({y},{x})")
                            break
                    if not ok:
                        break

                # range
                if result.pixels.min() < 0 or result.pixels.max() > 255:
                    ok = False
                    checks.append("RANGE")

                status = "✅" if ok else "❌"
                if ok:
                    passed += 1
                print(f"  {status} {label}  ({elapsed:.2f}s)", end="")
                if not ok:
                    print(f"  FAILS: {', '.join(checks)}", end="")
                print()

            except Exception as e:
                elapsed = time.time() - t0
                print(f"  ❌ {label}  ({elapsed:.2f}s)  EXCEPTION: {e}")

    # ── summary ──
    print(f"\n[3/3] Summary: {passed}/{total} passed")
    if passed == total:
        print("  All good! 🎉")
    else:
        print(f"  {total - passed} failures — check output above.")

    # Show output files
    pngs = sorted(OUT_DIR.glob("pixel_*.png"))
    print(f"\nOutput files ({len(pngs)} PNGs):")
    for p in pngs:
        fsize = os.path.getsize(p)
        print(f"  {p.name:40s}  {fsize:>8,d} bytes")

    print("\nDone.")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
