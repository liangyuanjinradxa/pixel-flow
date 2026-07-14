"""Unit tests for pixelizer — all dimensions, colour fidelity, edge cases."""

import pytest
import numpy as np
from pixelizer import Pixelizer, pixelize


# ── helpers ──────────────────────────────────

def random_image(h=480, w=640, seed=123):
    """Deterministic random image."""
    rng = np.random.RandomState(seed)
    return rng.randint(0, 256, (h, w, 3), dtype=np.uint8)


# ── palette extraction ───────────────────────

def test_kmeans_uniform():
    """Solid-colour image → 1-colour palette (all K converge to same)."""
    img = np.full((100, 100, 3), [128, 64, 32], dtype=np.uint8)
    result = pixelize(img, palette_size=4)
    # Every pixel should map to the same palette entry
    assert np.all(result.pixels[:, :, 0] == result.pixels[0, 0, 0])
    assert np.all(result.pixels[:, :, 1] == result.pixels[0, 0, 1])
    assert np.all(result.pixels[:, :, 2] == result.pixels[0, 0, 2])


def test_palette_size_exact():
    """Requested palette_size matches result."""
    for k in [2, 4, 8, 16]:
        img = random_image()
        result = pixelize(img, palette_size=k)
        assert result.palette_size == k


def test_palette_unique():
    """Palette entries should be distinct for a colourful image."""
    img = random_image(seed=7)
    result = pixelize(img, palette_size=16)
    unique = len(set(tuple(c) for c in result.palette))
    # At least 80% unique for a random image with K=16
    assert unique >= 12, f"Only {unique}/16 unique colours"


# ── matrix dimensions ────────────────────────

@pytest.mark.parametrize("matrix", [
    (32, 32),
    (16, 16),
    (8, 8),
    (8, 16),
    (16, 8),
    (1, 1),
    (1, 64),
    (64, 1),
    (13, 7),
    (22, 101),
    (100, 30),
])
def test_matrix_shape(matrix):
    """All matrix sizes produce correct output dimensions."""
    img = random_image()
    result = pixelize(img, palette_size=8, matrix=matrix)
    h, w = matrix
    assert result.shape == (h, w)
    assert result.pixels.shape == (h, w, 3)
    assert result.indices.shape == (h, w)


def test_one_pixel():
    """1×1 output — minimum viable matrix."""
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(1, 1))
    assert result.shape == (1, 1)
    assert result.indices[0, 0] in range(4)


# ── colour fidelity ─────────────────────────

def test_output_range():
    """All output pixels in [0, 255]."""
    img = random_image(seed=42)
    result = pixelize(img, palette_size=16, matrix=(32, 32))
    assert result.pixels.min() >= 0
    assert result.pixels.max() <= 255
    assert result.pixels.dtype == np.uint8


def test_palette_contains_output():
    """Every output pixel must be exactly one palette entry (quantisation)."""
    img = random_image(seed=99)
    result = pixelize(img, palette_size=8, matrix=(16, 16))
    palette_set = {tuple(c) for c in result.palette}
    for y in range(result.shape[0]):
        for x in range(result.shape[1]):
            color = tuple(result.pixels[y, x])
            assert color in palette_set, f"Pixel ({y},{x}) = {color} not in palette"


# ── roundtrip ────────────────────────────────

def test_to_pil():
    """to_pil() returns a valid PIL Image."""
    img = random_image()
    result = pixelize(img, palette_size=8, matrix=(20, 20))
    pil_img = result.to_pil()
    assert pil_img.size == (20, 20)
    assert pil_img.mode == "RGB"


def test_to_hex_matrix():
    """Hex matrix has correct structure."""
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(3, 5))
    hex_mat = result.to_hex_matrix()
    assert len(hex_mat) == 3
    assert len(hex_mat[0]) == 5
    assert all(c.startswith("#") for c in hex_mat[0])
    assert all(len(c) == 7 for c in hex_mat[0])


# ── reproducibility ─────────────────────────

def test_seed_determinism():
    """Same seed + same image → identical output."""
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    r2 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    assert np.array_equal(r1.pixels, r2.pixels)
    assert np.array_equal(r1.palette, r2.palette)
    assert np.array_equal(r1.indices, r2.indices)


def test_seed_divergence():
    """Different seeds → different palettes (likely)."""
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=16, seed=1).process(img)
    r2 = Pixelizer(palette_size=16, seed=999).process(img)
    # Palette should differ (extremely unlikely to match by chance)
    assert not np.array_equal(r1.palette, r2.palette)


# ── edge cases ───────────────────────────────

def test_tiny_image():
    """Image smaller than target matrix — upscales."""
    img = np.zeros((10, 10, 3), dtype=np.uint8)
    img[:, :5] = [255, 0, 0]
    img[:, 5:] = [0, 0, 255]
    result = pixelize(img, palette_size=4, matrix=(64, 64))
    assert result.shape == (64, 64)


def test_grayscale_input():
    """Grayscale (channel-last, but 2D) handled."""
    # simulate a grayscale loaded as single channel
    img_gray = np.random.RandomState(0).randint(0, 256, (200, 200)).astype(np.uint8)
    # load_image() converts to RGB, so we test that path
    from PIL import Image
    pil = Image.fromarray(img_gray, mode="L")
    result = pixelize(np.array(pil.convert("RGB")), palette_size=8, matrix=(16, 16))
    assert result.shape == (16, 16)


def test_palette_size_gt_pixels():
    """K > number of unique pixels → fewer actual colours."""
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    img[0, 0] = [255, 0, 0]
    img[0, 1] = [0, 255, 0]
    img[0, 2] = [0, 0, 255]
    r = pixelize(img, palette_size=256, matrix=(8, 8))
    # Should still work; palette may have duplicate/zero entries
    assert r.shape == (8, 8)
    assert r.palette.shape == (256, 3)


# ── PixelResult properties ───────────────────

def test_pixelresult_repr():
    img = random_image()
    r = pixelize(img, matrix=(7, 13))
    s = repr(r)
    assert "PixelResult" in s
    assert "shape=(7, 13)" in s
