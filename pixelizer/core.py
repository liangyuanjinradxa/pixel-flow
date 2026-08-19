"""
Pixelizer core: K-Means palette extraction + Floyd-Steinberg dithering.

All heavy loops are Numba JIT-compiled for near-C speed.
Supports arbitrary output matrix dimensions (N×M, both square and non-square).

Speed optimisations for Rock 5B+ (ARM64):
  - Palette extraction uses subsampled pixels (max 10,000)
  - Parallel prange disabled (Numba 0.56.4 segfaults on ARM64 with prange)
"""

import numpy as np
from PIL import Image, ImageEnhance
from numba import njit
from typing import Tuple

# ──────────────────────────────────────────────
#  K-Means colour quantisation (Numba JIT)
# ──────────────────────────────────────────────

MAX_SAMPLE_PIXELS = 10_000  # subsample for K-Means speed


@njit(cache=True)
def _min_distances(pixels: np.ndarray, centroids: np.ndarray, c: int) -> np.ndarray:
    """Compute minimum squared distance from each pixel to the first c centroids."""
    n = pixels.shape[0]
    dists = np.empty(n, dtype=np.float64)
    for i in range(n):
        best = 1e18
        pi0, pi1, pi2 = float(pixels[i, 0]), float(pixels[i, 1]), float(pixels[i, 2])
        for j in range(c):
            dr = pi0 - centroids[j, 0]
            dg = pi1 - centroids[j, 1]
            db = pi2 - centroids[j, 2]
            d = dr * dr + dg * dg + db * db
            if d < best:
                best = d
        dists[i] = best
    return dists


@njit(cache=True)
def _assign_labels(pixels: np.ndarray, centroids: np.ndarray) -> np.ndarray:
    """Assign each pixel to nearest centroid (single-thread, ARM64-safe)."""
    n = pixels.shape[0]
    k = centroids.shape[0]
    labels = np.empty(n, dtype=np.int32)
    for i in range(n):
        best = 0
        best_dist = 1e18
        pi0, pi1, pi2 = float(pixels[i, 0]), float(pixels[i, 1]), float(pixels[i, 2])
        for j in range(k):
            dr = pi0 - centroids[j, 0]
            dg = pi1 - centroids[j, 1]
            db = pi2 - centroids[j, 2]
            dist = dr * dr + dg * dg + db * db
            if dist < best_dist:
                best_dist = dist
                best = j
        labels[i] = best
    return labels


@njit(cache=True)
def _update_centroids(pixels: np.ndarray, labels: np.ndarray, k: int) -> np.ndarray:
    """Compute new centroids as mean of assigned pixels."""
    sums = np.zeros((k, 3), dtype=np.float64)
    counts = np.zeros(k, dtype=np.int32)
    n = pixels.shape[0]
    for i in range(n):
        lbl = labels[i]
        sums[lbl, 0] += pixels[i, 0]
        sums[lbl, 1] += pixels[i, 1]
        sums[lbl, 2] += pixels[i, 2]
        counts[lbl] += 1
    centroids = np.zeros((k, 3), dtype=np.float64)
    for j in range(k):
        if counts[j] > 0:
            inv = 1.0 / counts[j]
            centroids[j, 0] = sums[j, 0] * inv
            centroids[j, 1] = sums[j, 1] * inv
            centroids[j, 2] = sums[j, 2] * inv
    return centroids


def kmeans_palette(
    pixels: np.ndarray,
    k: int = 16,
    max_iters: int = 20,
    seed: int = 42,
) -> np.ndarray:
    """
    Extract dominant colour palette via K-Means.
    Uses pixel subsampling for speed on large images.

    Args:
        pixels: (N, 3) float64 array in [0, 255]
        k: number of palette colours
        max_iters: max K-Means iterations
        seed: random seed

    Returns:
        (k, 3) uint8 palette array
    """
    n = pixels.shape[0]

    # Subsample for speed (K-Means converges fine with ~10k pixels)
    if n > MAX_SAMPLE_PIXELS:
        rng = np.random.RandomState(seed)
        idx = rng.choice(n, MAX_SAMPLE_PIXELS, replace=False)
        pixels = pixels[idx]
        n = MAX_SAMPLE_PIXELS

    rng = np.random.RandomState(seed)
    centroids = np.empty((k, 3), dtype=np.float64)

    # k-means++ initialisation
    idx = rng.randint(0, n)
    centroids[0] = pixels[idx].astype(np.float64)

    for c in range(1, k):
        dists = _min_distances(pixels, centroids, c)
        total = dists.sum()
        if total == 0.0:
            # All points coincide with existing centroids — pick random
            probs = np.ones(n) / n
        else:
            probs = dists / total

        idx = rng.choice(n, p=probs)
        centroids[c] = pixels[idx].astype(np.float64)

    # Lloyd iterations
    for _ in range(max_iters):
        labels = _assign_labels(pixels, centroids)
        new_centroids = _update_centroids(pixels, labels, k)
        if np.allclose(centroids, new_centroids):
            break
        centroids = new_centroids

    return np.clip(np.round(centroids), 0, 255).astype(np.uint8)


# ──────────────────────────────────────────────
#  Floyd-Steinberg error-diffusion dithering
# ──────────────────────────────────────────────

@njit(cache=True)
def _closest_palette(color: np.ndarray, palette: np.ndarray) -> int:
    """Return index of nearest palette colour."""
    k = palette.shape[0]
    best = 0
    best_dist = 1e18
    c0, c1, c2 = float(color[0]), float(color[1]), float(color[2])
    for j in range(k):
        dr = c0 - palette[j, 0]
        dg = c1 - palette[j, 1]
        db = c2 - palette[j, 2]
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best = j
    return best


@njit(cache=True)
def _dither_floyd_steinberg(
    image: np.ndarray,
    palette: np.ndarray,
    pidx: np.ndarray,
    out: np.ndarray,
    h: int,
    w: int,
) -> None:
    """
    Floyd-Steinberg error diffusion, in-place on 'image'.
    Writes quantised result to 'out', palette indices to 'pidx'.

    Error kernel (→ right / ↓):
            *   7/16
      3/16  5/16  1/16
    """
    for y in range(h):
        for x in range(w):
            old = image[y, x].copy()
            best = _closest_palette(old, palette)
            new_color = palette[best].astype(np.float64)
            out[y, x] = new_color
            pidx[y, x] = best

            err = old - new_color

            if x + 1 < w:
                image[y, x + 1] += err * (7.0 / 16.0)
            if y + 1 < h:
                if x > 0:
                    image[y + 1, x - 1] += err * (3.0 / 16.0)
                image[y + 1, x] += err * (5.0 / 16.0)
                if x + 1 < w:
                    image[y + 1, x + 1] += err * (1.0 / 16.0)


@njit(cache=True)
def _quantize_nearest(
    image: np.ndarray,
    palette: np.ndarray,
    pidx: np.ndarray,
    out: np.ndarray,
    h: int,
    w: int,
) -> None:
    """Nearest-palette quantisation without error diffusion.

    Produces clean flat colour blocks — better for small LED matrices where
    dithering noise blends into washed-out brightness.
    """
    for y in range(h):
        for x in range(w):
            best = _closest_palette(image[y, x], palette)
            out[y, x] = palette[best].astype(np.float64)
            pidx[y, x] = best


# ──────────────────────────────────────────────
#  Pixelizer class
# ──────────────────────────────────────────────

class Pixelizer:
    """
    Convert images to pixel art with configurable palette and matrix size.

    Example:
        px = Pixelizer(palette_size=16, matrix=(22, 101))
        result = px.process("photo.jpg")
        # result.pixels     → (H, W, 3) uint8 RGB matrix
        # result.palette    → (K, 3) uint8 sorted palette
        # result.indices    → (H, W) int32 palette index per pixel
    """

    def __init__(
        self,
        palette_size: int = 16,
        matrix: Tuple[int, int] = (22, 101),
        max_iters: int = 20,
        seed: int = 42,
        dither: bool = True,
        saturate: float = 1.0,
    ):
        """
        Args:
            palette_size: number of colours in palette (K)
            matrix: target output dimensions (rows, cols) — can be non-square
            max_iters: K-Means iteration cap
            seed: RNG seed for reproducible palettes
            dither: apply Floyd-Steinberg error diffusion (default True).
                    Disable for small LED matrices — dither noise blends into
                    washed-out brightness and indistinct colour blocks.
            saturate: colour saturation multiplier applied before palette
                    extraction and quantisation (default 1.0). Values > 1.0
                    make colour blocks pop on washed-out or low-contrast video.
        """
        self.palette_size = palette_size
        self.matrix = matrix
        self.max_iters = max_iters
        self.seed = seed
        self.dither = dither
        self.saturate = saturate

    def process(self, image: np.ndarray) -> "PixelResult":
        """
        Run full pixelisation pipeline on an RGB image array.

        Args:
            image: (H, W, 3) uint8 or float RGB array

        Returns:
            PixelResult with pixels, palette, indices
        """
        if image.dtype != np.float64:
            image = image.astype(np.float64)

        if self.saturate != 1.0:
            pil_full = Image.fromarray(image.astype(np.uint8))
            pil_full = ImageEnhance.Color(pil_full).enhance(self.saturate)
            image = np.array(pil_full).astype(np.float64)

        h, w = image.shape[:2]
        target_h, target_w = self.matrix

        # --- step 1: extract palette from subsampled pixels ---
        pixels_flat = image.reshape(-1, 3)
        palette = kmeans_palette(
            pixels_flat, k=self.palette_size, max_iters=self.max_iters, seed=self.seed
        )

        # --- step 2: downscale to target matrix dimensions ---
        pil_img = Image.fromarray(image.astype(np.uint8))
        pil_small = pil_img.resize((target_w, target_h), Image.LANCZOS)
        small = np.array(pil_small).astype(np.float64)
        if small.ndim == 2:  # grayscale → RGB
            small = np.stack([small, small, small], axis=-1)

        # --- step 3: quantise (Floyd-Steinberg dithering or plain nearest) ---
        out = np.empty_like(small)
        pidx = np.empty((target_h, target_w), dtype=np.int32)
        if self.dither:
            work = small.copy()
            _dither_floyd_steinberg(work, palette.astype(np.float64), pidx, out, target_h, target_w)
        else:
            _quantize_nearest(small, palette.astype(np.float64), pidx, out, target_h, target_w)

        return PixelResult(
            pixels=out.astype(np.uint8),
            palette=palette,
            indices=pidx,
        )


class PixelResult:
    """Output of Pixelizer.process()."""

    def __init__(self, pixels: np.ndarray, palette: np.ndarray, indices: np.ndarray):
        self.pixels = pixels       # (H, W, 3) uint8
        self.palette = palette     # (K, 3) uint8
        self.indices = indices     # (H, W) int32 → palette index per pixel

    @property
    def shape(self) -> Tuple[int, int]:
        return self.pixels.shape[:2]

    @property
    def palette_size(self) -> int:
        return self.palette.shape[0]

    def to_pil(self) -> Image.Image:
        """Convert result back to PIL Image (1:1 native matrix size)."""
        return Image.fromarray(self.pixels)

    def to_pil_upscaled(self, scale: int = 16) -> Image.Image:
        """NEAREST upscale for viewing tiny pixel art at human-visible size.

        Args:
            scale: integer multiplier (e.g. 16 → 32×32 becomes 512×512)
        """
        h, w = self.pixels.shape[:2]
        return self.to_pil().resize((w * scale, h * scale), Image.NEAREST)

    def to_pil_grid(
        self,
        scale: int = 16,
        grid_color: Tuple[int, int, int] = (60, 60, 60),
    ) -> Image.Image:
        """NEAREST upscale with matrix grid overlay — shows cell boundaries.

        Grid lines are semi-transparent (50% blend with base pixel) so content
        remains visible.  Useful for verifying alignment with WS2812 layouts,
        testing pixel-art sprites, and inspecting dither patterns.

        Args:
            scale: integer multiplier per pixel
            grid_color: RGB tuple for grid lines

        Returns:
            PIL Image at (matrix_w * scale, matrix_h * scale)
        """
        return upscale_with_grid(self.pixels, scale, grid_color)

    def to_hex_matrix(self) -> list:
        """Return matrix of hex colour strings like ['#FF0000', ...]."""
        p = self.pixels
        h, w = p.shape[:2]
        flat = p.reshape(-1, 3)
        hex_strs = [f"#{r:02X}{g:02X}{b:02X}" for r, g, b in flat]
        return [hex_strs[i * w:(i + 1) * w] for i in range(h)]

    def to_ws2812(self, config=None, serpentine: bool = True, brightness: float = 1.0, **kwargs):
        """Convert to WS2812B LED matrix output.

        Args:
            config: WS2812Config object, or path to JSON config file.
                    If None, auto-generates a serpentine config from this result's shape.
            serpentine: used only when config is None (auto-generate mode)
            brightness: global brightness 0.0-1.0 (used when config is None)
            **kwargs: passed to generate_serpentine_config (start_corner, etc.)

        Returns:
            WS2812Output object

        Example:
            # With config file:
            result = pixelize(img, matrix=(22, 101))
            ws = result.to_ws2812("my_matrix.json")

            # Auto-generate (single serpentine panel):
            ws = result.to_ws2812(brightness=0.5)
        """
        from pixelizer.ws2812 import WS2812Output, WS2812Config, load_config, generate_serpentine_config

        if config is None:
            w, h = self.shape[1], self.shape[0]
            config = generate_serpentine_config(w, h, brightness=brightness, **kwargs)
        elif isinstance(config, str):
            config = load_config(config)

        return WS2812Output(self, config)

    def __repr__(self):
        return f"PixelResult(shape={self.shape}, palette_size={self.palette_size})"


# ──────────────────────────────────────────────
#  Convenience functions
# ──────────────────────────────────────────────

def upscale_with_grid(
    pixels: np.ndarray,
    scale: int = 16,
    grid_color: Tuple[int, int, int] = (60, 60, 60),
) -> Image.Image:
    """NEAREST upscale pixel array with grid overlay.

    Args:
        pixels: (H, W, 3) uint8 RGB array
        scale: integer multiplier per pixel
        grid_color: RGB tuple for grid lines

    Returns:
        PIL Image at (H * scale, W * scale)
    """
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


def load_image(path: str) -> np.ndarray:
    """Load image file as (H, W, 3) uint8 RGB array."""
    img = Image.open(path).convert("RGB")
    return np.array(img)


def pixelize(
    image: np.ndarray,
    palette_size: int = 16,
    matrix: Tuple[int, int] = (22, 101),
    **kwargs,
) -> PixelResult:
    """One-shot convenience: pixelize an image array.

    Pass `dither=False` for clean flat colour blocks (recommended on small
    LED matrices where Floyd-Steinberg noise reads as washed-out white).
    """
    px = Pixelizer(palette_size=palette_size, matrix=matrix, **kwargs)
    return px.process(image)
