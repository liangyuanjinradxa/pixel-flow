#!/usr/bin/env python3
"""Export pixelized images or videos as Zephyr firmware frame data."""

import argparse
from pathlib import Path

from pixelizer.firmware import (
    image_to_firmware_frames,
    video_to_firmware_frames,
    write_preview_frames,
    write_zephyr_header,
)


DEFAULT_HEADER = (
    Path(__file__).resolve().parent
    / "firmware"
    / "zephyr_ws2812_logo"
    / "src"
    / "generated_frames.h"
)


def _matrix(text: str) -> tuple[int, int]:
    try:
        rows_text, cols_text = text.lower().split("x", 1)
        rows = int(rows_text)
        cols = int(cols_text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("matrix must look like 32x32") from exc
    if rows <= 0 or cols <= 0:
        raise argparse.ArgumentTypeError("matrix dimensions must be positive")
    return rows, cols


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--size",
        type=_matrix,
        default=(22, 101),
        help="target matrix as ROWSxCOLS (default: 22x101)",
    )
    parser.add_argument(
        "--palette",
        type=int,
        default=16,
        help="palette size for pixelization (default: 16)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_HEADER,
        help=f"output Zephyr header (default: {DEFAULT_HEADER})",
    )
    parser.add_argument(
        "--preview-dir",
        type=Path,
        help="optional directory for native/upscaled PNG previews",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="K-Means seed (default: 42)",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert an image or video into Zephyr WS2812 frame data"
    )
    sub = parser.add_subparsers(dest="kind", required=True)

    image = sub.add_parser("image", help="export one image as one firmware frame")
    image.add_argument("input", type=Path)
    image.add_argument("--frame-ms", type=int, default=1000)
    _add_common_args(image)

    video = sub.add_parser("video", help="export a video as firmware frames")
    video.add_argument("input", type=Path)
    video.add_argument("--fps", type=int, default=15)
    video.add_argument("--limit", type=int, help="maximum number of frames")
    _add_common_args(video)

    args = parser.parse_args()

    if args.kind == "image":
        frames = image_to_firmware_frames(
            args.input,
            matrix=args.size,
            palette_size=args.palette,
            frame_ms=args.frame_ms,
            seed=args.seed,
        )
    else:
        frames = video_to_firmware_frames(
            args.input,
            matrix=args.size,
            fps=args.fps,
            palette_size=args.palette,
            limit=args.limit,
            seed=args.seed,
        )

    write_zephyr_header(frames, args.output)
    if args.preview_dir:
        write_preview_frames(frames, args.preview_dir)

    print(
        f"Wrote {frames.frame_count} frame(s), "
        f"{frames.width}x{frames.height}, {frames.frame_ms} ms/frame"
    )
    print(f"Header: {args.output}")
    if args.preview_dir:
        print(f"Preview: {args.preview_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
