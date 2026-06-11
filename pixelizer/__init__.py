"""
Pixelizer — image/video to pixel art converter.

Pipeline:
  1. Extract dominant color palette via K-Means (Numba JIT)
  2. Downscale to target matrix dimensions
  3. Floyd-Steinberg error-diffusion dithering
  4. Output as RGB pixel matrix

Supports arbitrary matrix sizes: 32×32, 16×16, 8×16, etc.
"""

from pixelizer.core import Pixelizer, PixelResult, pixelize, load_image
from pixelizer.animator import (
    AIProvider,
    OpenAIProvider,
    AnthropicProvider,
    Animator,
)

__all__ = [
    "Pixelizer",
    "PixelResult",
    "pixelize",
    "load_image",
    "AIProvider",
    "OpenAIProvider",
    "AnthropicProvider",
    "Animator",
]
