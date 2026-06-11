#!/usr/bin/env python3
"""Minimal test runner — no pytest needed. Runs same test suite."""

import sys
import traceback
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pixelizer import Pixelizer, pixelize


def random_image(h=480, w=640, seed=123):
    rng = np.random.RandomState(seed)
    return rng.randint(0, 256, (h, w, 3), dtype=np.uint8)


passed = 0
failed = 0

def check(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        print(f"  ✅ {name}")
    except Exception as e:
        failed += 1
        print(f"  ❌ {name}: {e}")

# ── palette extraction ──

def test_kmeans_uniform():
    img = np.full((100, 100, 3), [128, 64, 32], dtype=np.uint8)
    result = pixelize(img, palette_size=4)
    c0 = tuple(result.pixels[0, 0])
    for y in range(result.shape[0]):
        for x in range(result.shape[1]):
            assert tuple(result.pixels[y, x]) == c0, f"({y},{x}) diverges"

def test_palette_size_exact():
    for k in [2, 4, 8, 16]:
        img = random_image()
        result = pixelize(img, palette_size=k)
        assert result.palette_size == k

def test_palette_unique():
    img = random_image(seed=7)
    result = pixelize(img, palette_size=16)
    unique = len(set(tuple(c) for c in result.palette))
    assert unique >= 12, f"Only {unique}/16 unique"

# ── matrix dimensions ──

MATRIX_CASES = [
    (32, 32), (16, 16), (8, 8), (8, 16), (16, 8),
    (1, 1), (1, 64), (64, 1), (13, 7), (100, 30),
]

def _make_matrix_test(mat):
    def _inner():
        img = random_image()
        result = pixelize(img, palette_size=8, matrix=mat)
        h, w = mat
        assert result.shape == (h, w)
        assert result.pixels.shape == (h, w, 3)
        assert result.indices.shape == (h, w)
    return _inner

def test_one_pixel():
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(1, 1))
    assert result.shape == (1, 1)
    assert result.indices[0, 0] in range(4)

# ── colour fidelity ──

def test_output_range():
    img = random_image(seed=42)
    result = pixelize(img, palette_size=16, matrix=(32, 32))
    assert result.pixels.min() >= 0
    assert result.pixels.max() <= 255
    assert result.pixels.dtype == np.uint8

def test_palette_contains_output():
    img = random_image(seed=99)
    result = pixelize(img, palette_size=8, matrix=(16, 16))
    palette_set = {tuple(c) for c in result.palette}
    for y in range(result.shape[0]):
        for x in range(result.shape[1]):
            color = tuple(result.pixels[y, x])
            assert color in palette_set, f"Pixel ({y},{x}) = {color} not in palette"

# ── roundtrip ──

def test_to_pil():
    from PIL import Image
    img = random_image()
    result = pixelize(img, palette_size=8, matrix=(20, 20))
    pil_img = result.to_pil()
    assert pil_img.size == (20, 20)
    assert pil_img.mode == "RGB"

def test_to_hex_matrix():
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(3, 5))
    hex_mat = result.to_hex_matrix()
    assert len(hex_mat) == 3
    assert len(hex_mat[0]) == 5
    assert all(c.startswith("#") for c in hex_mat[0])
    assert all(len(c) == 7 for c in hex_mat[0])

# ── reproducibility ──

def test_seed_determinism():
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    r2 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    assert np.array_equal(r1.pixels, r2.pixels)
    assert np.array_equal(r1.palette, r2.palette)
    assert np.array_equal(r1.indices, r2.indices)

def test_seed_divergence():
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=16, seed=1).process(img)
    r2 = Pixelizer(palette_size=16, seed=999).process(img)
    assert not np.array_equal(r1.palette, r2.palette)

# ── edge cases ──

def test_tiny_image():
    img = np.zeros((10, 10, 3), dtype=np.uint8)
    img[:, :5] = [255, 0, 0]
    img[:, 5:] = [0, 0, 255]
    result = pixelize(img, palette_size=4, matrix=(64, 64))
    assert result.shape == (64, 64)

def test_grayscale_input():
    from PIL import Image
    img_gray = np.random.RandomState(0).randint(0, 256, (200, 200)).astype(np.uint8)
    pil = Image.fromarray(img_gray, mode="L")
    result = pixelize(np.array(pil.convert("RGB")), palette_size=8, matrix=(16, 16))
    assert result.shape == (16, 16)

def test_palette_size_gt_pixels():
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    img[0, 0] = [255, 0, 0]
    img[0, 1] = [0, 255, 0]
    img[0, 2] = [0, 0, 255]
    r = pixelize(img, palette_size=256, matrix=(8, 8))
    assert r.shape == (8, 8)
    assert r.palette.shape == (256, 3)

def test_pixelresult_repr():
    img = random_image()
    r = pixelize(img, matrix=(7, 13))
    s = repr(r)
    assert "PixelResult" in s
    assert "shape=(7, 13)" in s

# ──────────────────────────────────────────────

print("=" * 60)
print("Pixelizer Unit Tests")
print("=" * 60)
print()

# Register all tests
tests = [
    ("kmeans_uniform", test_kmeans_uniform),
    ("palette_size_exact", test_palette_size_exact),
    ("palette_unique", test_palette_unique),
]

for mat in MATRIX_CASES:
    name = f"matrix_shape_{mat[0]}x{mat[1]}"
    tests.append((name, _make_matrix_test(mat)))

tests += [
    ("one_pixel", test_one_pixel),
    ("output_range", test_output_range),
    ("palette_contains_output", test_palette_contains_output),
    ("to_pil", test_to_pil),
    ("to_hex_matrix", test_to_hex_matrix),
    ("seed_determinism", test_seed_determinism),
    ("seed_divergence", test_seed_divergence),
    ("tiny_image", test_tiny_image),
    ("grayscale_input", test_grayscale_input),
    ("palette_size_gt_pixels", test_palette_size_gt_pixels),
    ("pixelresult_repr", test_pixelresult_repr),
]

for name, fn in tests:
    check(name, fn)

print()
print(f"Results: {passed}/{passed+failed} passed", end="")
if failed:
    print(f", {failed} FAILED ❌")
else:
    print("  🎉")
print()
sys.exit(0 if failed == 0 else 1)
