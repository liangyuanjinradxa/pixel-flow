"""
Pixelizer — image/video to pixel art converter.

Pipeline:
  1. Extract dominant color palette via K-Means (Numba JIT)
  2. Downscale to target matrix dimensions
  3. Floyd-Steinberg error-diffusion dithering
  4. Output as RGB pixel matrix

Supports arbitrary matrix sizes: 32×32, 16×16, 8×16, etc.
"""

from pixelizer.core import Pixelizer, PixelResult, pixelize, load_image, upscale_with_grid
from pixelizer.animator import (
    AIProvider,
    OpenAIProvider,
    AnthropicProvider,
    Animator,
)
from pixelizer.ws2812 import (
    WS2812Config, WS2812Output, LEDMapping, DataLine,
    load_config, save_config, pixelize_for_ws2812,
    generate_serpentine_config, generate_multi_panel_config,
)
from pixelizer.firmware import (
    FirmwareFrames,
    find_ffmpeg,
    frame_ms_for_fps,
    image_to_firmware_frames,
    iter_video_pixel_results,
    video_to_firmware_frames,
    write_preview_frames,
    write_zephyr_header,
)

__all__ = [
    "Pixelizer",
    "PixelResult",
    "pixelize",
    "load_image",
    "upscale_with_grid",
    "WS2812Config",
    "WS2812Output",
    "LEDMapping",
    "DataLine",
    "load_config",
    "save_config",
    "pixelize_for_ws2812",
    "generate_serpentine_config",
    "generate_multi_panel_config",
    "FirmwareFrames",
    "find_ffmpeg",
    "frame_ms_for_fps",
    "image_to_firmware_frames",
    "iter_video_pixel_results",
    "video_to_firmware_frames",
    "write_preview_frames",
    "write_zephyr_header",
    "AIProvider",
    "OpenAIProvider",
    "AnthropicProvider",
    "Animator",
]
