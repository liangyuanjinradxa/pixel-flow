"""Firmware export helpers for Pixel Flow frame data."""

from __future__ import annotations

import shutil
import subprocess
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Optional, Tuple

import numpy as np

from pixelizer.core import PixelResult, load_image, pixelize


MatrixSize = Tuple[int, int]


FFMPEG_CANDIDATES = (
    "/Applications/TRAE SOLO CN.app/Contents/Resources/app/bin/ffmpeg",
    "/Applications/Trae CN.app/Contents/Resources/app/bin/ffmpeg",
    "/Applications/Free Download Manager.app/Contents/MacOS/ffmpeg",
)


@dataclass(frozen=True)
class FirmwareFrames:
    """Pixel frames ready to embed in firmware."""

    frames: np.ndarray
    frame_ms: int
    name: str = "pixel_flow_media"

    def __post_init__(self) -> None:
        frames = np.asarray(self.frames)
        if frames.ndim != 4 or frames.shape[-1] != 3:
            raise ValueError("frames must have shape (frame_count, height, width, 3)")
        if frames.dtype != np.uint8:
            raise ValueError("frames must be uint8 RGB data")
        if self.frame_ms < 0:
            raise ValueError("frame_ms must be >= 0")

    @property
    def frame_count(self) -> int:
        return int(self.frames.shape[0])

    @property
    def height(self) -> int:
        return int(self.frames.shape[1])

    @property
    def width(self) -> int:
        return int(self.frames.shape[2])


def image_to_firmware_frames(
    image_path: str | Path,
    matrix: MatrixSize = (22, 101),
    palette_size: int = 16,
    frame_ms: int = 1000,
    **pixelize_kwargs,
) -> FirmwareFrames:
    """Pixelize one image and wrap it as a one-frame firmware animation."""
    image = load_image(str(image_path))
    result = pixelize(
        image,
        palette_size=palette_size,
        matrix=matrix,
        **pixelize_kwargs,
    )
    return FirmwareFrames(result.pixels[None, :, :, :], frame_ms=frame_ms)


def find_ffmpeg() -> str:
    """Return an ffmpeg executable path from env, PATH, or common macOS bundles."""
    for key in ("PIXEL_FLOW_FFMPEG", "FFMPEG_BINARY", "FFMPEG"):
        value = os.environ.get(key)
        if value and Path(value).is_file():
            return value

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is not None:
        return ffmpeg

    for candidate in FFMPEG_CANDIDATES:
        if Path(candidate).is_file():
            return candidate

    raise RuntimeError(
        "ffmpeg is required for video export; set PIXEL_FLOW_FFMPEG to its path"
    )


def video_to_firmware_frames(
    video_path: str | Path,
    matrix: MatrixSize = (22, 101),
    fps: int = 15,
    palette_size: int = 16,
    limit: Optional[int] = None,
    **pixelize_kwargs,
) -> FirmwareFrames:
    """Decode a video with ffmpeg and pixelize frames for firmware playback."""
    frames = [
        result.pixels
        for result in iter_video_pixel_results(
            video_path,
            matrix=matrix,
            fps=fps,
            palette_size=palette_size,
            limit=limit,
            **pixelize_kwargs,
        )
    ]

    return FirmwareFrames(np.stack(frames).astype(np.uint8), frame_ms=frame_ms_for_fps(fps))


def frame_ms_for_fps(fps: int) -> int:
    """Return the integer firmware frame period for a requested fps."""
    if fps <= 0:
        raise ValueError("fps must be > 0")
    return max(1, round(1000 / fps))


def iter_video_pixel_results(
    video_path: str | Path,
    matrix: MatrixSize = (22, 101),
    fps: int = 15,
    palette_size: int = 16,
    limit: Optional[int] = None,
    **pixelize_kwargs,
) -> Iterator[PixelResult]:
    """Decode a video with ffmpeg and yield pixelized frames one at a time."""
    frame_ms_for_fps(fps)
    ffmpeg = find_ffmpeg()

    rows, cols = matrix
    frame_size = rows * cols * 3
    cmd = [
        ffmpeg,
        "-nostdin",
        "-i",
        str(video_path),
        "-vf",
        f"fps={fps},scale={cols}:{rows}:flags=lanczos,format=rgb24",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-v",
        "error",
        "-nostats",
        "pipe:1",
    ]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.stdout is None:
        raise RuntimeError("failed to open ffmpeg stdout")

    frame_count = 0
    try:
        while True:
            raw = proc.stdout.read(frame_size)
            if len(raw) == 0:
                break
            if len(raw) != frame_size:
                raise RuntimeError("ffmpeg returned a truncated frame")

            frame = np.frombuffer(raw, dtype=np.uint8).reshape((rows, cols, 3))
            result = pixelize(
                frame,
                palette_size=palette_size,
                matrix=matrix,
                **pixelize_kwargs,
            )
            yield result

            frame_count += 1
            if limit is not None and frame_count >= limit:
                proc.terminate()
                break
    finally:
        if proc.stdout is not None:
            proc.stdout.close()

    stderr = proc.stderr.read().decode(errors="replace") if proc.stderr is not None else ""
    ret = proc.wait()
    if ret not in (0, -15) and frame_count == 0:
        raise RuntimeError(f"ffmpeg failed with code {ret}: {stderr.strip()}")
    if frame_count == 0:
        raise RuntimeError("no frames decoded from video")


def write_preview_frames(
    frames: FirmwareFrames,
    output_dir: str | Path,
    *,
    native: bool = True,
    upscaled: bool = True,
    scale: int = 12,
) -> None:
    """Save preview PNGs for exported firmware frames."""
    from PIL import Image

    out = Path(output_dir)
    if native:
        native_dir = out / "native"
        native_dir.mkdir(parents=True, exist_ok=True)
    if upscaled:
        upscaled_dir = out / "upscaled"
        upscaled_dir.mkdir(parents=True, exist_ok=True)

    for idx, frame in enumerate(frames.frames):
        img = Image.fromarray(frame)
        if native:
            img.save(native_dir / f"{idx:05d}.png")
        if upscaled:
            h, w = frame.shape[:2]
            img.resize((w * scale, h * scale), Image.Resampling.NEAREST).save(
                upscaled_dir / f"{idx:05d}.png"
            )


def write_zephyr_header(
    frames: FirmwareFrames,
    output_path: str | Path,
    *,
    guard: str = "PIXEL_FLOW_GENERATED_FRAMES_H_",
) -> None:
    """Write a C header consumed by the Zephyr WS2812 firmware."""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "/* Generated by export_zephyr_media.py. */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <stdint.h>",
        "",
        f"#define PIXEL_FLOW_MEDIA_WIDTH {frames.width}U",
        f"#define PIXEL_FLOW_MEDIA_HEIGHT {frames.height}U",
        f"#define PIXEL_FLOW_MEDIA_FRAME_COUNT {frames.frame_count}U",
        f"#define PIXEL_FLOW_MEDIA_FRAME_MS {frames.frame_ms}U",
        "",
    ]

    if frames.frame_count > 0:
        lines.extend(
            [
                "static const uint8_t pixel_flow_media_frames"
                "[PIXEL_FLOW_MEDIA_FRAME_COUNT]"
                "[PIXEL_FLOW_MEDIA_HEIGHT]"
                "[PIXEL_FLOW_MEDIA_WIDTH][3] = {",
            ]
        )
        for frame in frames.frames:
            lines.append("\t{")
            for row in frame:
                values = ", ".join(_format_rgb(pixel) for pixel in row)
                lines.append(f"\t\t{{ {values} }},")
            lines.append("\t},")
        lines.append("};")
        lines.append("")

    lines.extend([f"#endif /* {guard} */", ""])
    output.write_text("\n".join(lines), encoding="utf-8")


def _format_rgb(pixel: Iterable[int]) -> str:
    r, g, b = (int(v) for v in pixel)
    return f"{{ 0x{r:02X}, 0x{g:02X}, 0x{b:02X} }}"
