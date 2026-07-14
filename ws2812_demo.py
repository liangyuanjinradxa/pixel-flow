#!/usr/bin/env python3
"""
WS2812B LED matrix demo — pixelize images using a JSON config file.

Usage:
    python3 ws2812_demo.py photo.jpg --config ws2812_config.json
    python3 ws2812_demo.py --generate 32x32 --output auto_config.json
    python3 ws2812_demo.py --generate-multi 8x8 2x2 --gpios 18,12,13,19

Config file format (JSON):
{
    "matrix": {"width": 32, "height": 32},
    "global_brightness": 0.8,
    "lines": [
        {
            "id": 0,
            "gpio": 18,
            "leds": [
                {"index": 0, "x": 0, "y": 0},
                {"index": 1, "x": 1, "y": 0},
                ...
            ]
        }
    ]
}

Output formats:
  - .bin (GRB bytes per line): for microcontrollers
  - .txt (hex dump): for serial/debugging
  - .json (metadata): for web apps
  - _preview.png: upscaled RGB preview
"""

import sys
import os
import argparse
import json
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pixelizer import pixelize, load_image
from pixelizer.ws2812 import (
    WS2812Output, load_config, save_config,
    generate_serpentine_config, generate_multi_panel_config,
    pixelize_for_ws2812,
)

OUT_DIR = Path(__file__).resolve().parent / "output" / "ws2812"


def export_result(ws: WS2812Output, stem: str):
    """Export WS2812Output to multiple formats, one file per data line."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for line in ws.lines:
        line_stem = f"{stem}_line{line.id}_gpio{line.gpio}"

        # Binary GRB per line
        bin_path = OUT_DIR / f"{line_stem}.bin"
        ws.save_binary(str(bin_path), format="grb", line_id=line.id)

        # Hex dump per line
        txt_path = OUT_DIR / f"{line_stem}.txt"
        with open(txt_path, "w") as f:
            f.write(ws.to_hex_dump(line_id=line.id))

    # JSON metadata
    json_path = OUT_DIR / f"{stem}.json"
    metadata = {
        "config_name": ws.config.name,
        "width": ws.config.width,
        "height": ws.config.height,
        "num_lines": ws.config.num_lines,
        "total_leds": ws.config.total_leds,
        "brightness": ws.brightness,
        "lines": [
            {
                "id": line.id,
                "gpio": line.gpio,
                "num_leds": line.num_leds,
                "comment": line.comment,
            }
            for line in ws.lines
        ],
    }
    with open(json_path, "w") as f:
        json.dump(metadata, f, indent=2)

    # Preview PNG
    png_path = OUT_DIR / f"{stem}_preview.png"
    ws.result.to_pil_upscaled(scale=16).save(str(png_path))

    # Validation report
    report = ws.validate_mapping()
    print(f"  Mapping: {report['covered']}/{report['total_matrix_pixels']} pixels covered, "
          f"{report['unmapped_pixels']} unmapped")
    if report['missing']:
        print(f"  WARNING: {len(report['missing'])} LEDs have out-of-range coordinates")

    print(f"  {stem}: {ws.config.num_lines} lines, {ws.config.total_leds} LEDs → {OUT_DIR}/")


def process_image(image_path: str, config_path: str, palette_size=16,
                  brightness_override=None):
    """Pixelize image using config file and export."""
    print(f"Loading config: {config_path}")
    config = load_config(config_path)
    print(f"  Matrix: {config.width}x{config.height}, "
          f"{config.num_lines} lines, {config.total_leds} LEDs")

    print(f"\nLoading image: {image_path}")
    img = load_image(image_path)
    print(f"  Image: {img.shape[1]}x{img.shape[0]}")

    print(f"\nPixelizing → {config.width}x{config.height}, K={palette_size}")
    t0 = time.time()

    ws = pixelize_for_ws2812(img, config, palette_size=palette_size,
                             brightness_override=brightness_override)

    elapsed = time.time() - t0
    print(f"  Done in {elapsed:.2f}s")

    stem = Path(image_path).stem + f"_{config.width}x{config.height}"
    export_result(ws, stem)


def generate_and_save(args):
    """Generate config file for common patterns."""
    size = args.generate
    rows, cols = map(int, size.split("x"))
    gpio = args.gpio or 18
    corner = args.corner or "top-left"
    brightness = args.brightness if args.brightness is not None else 1.0

    print(f"Generating serpentine config: {cols}x{rows}, GPIO {gpio}, corner={corner}")
    config = generate_serpentine_config(cols, rows, gpio=gpio,
                                        start_corner=corner, brightness=brightness)

    output = args.output or f"ws2812_auto_{cols}x{rows}.json"
    save_config(config, output)
    print(f"  Saved: {output} ({config.total_leds} LEDs)")

    # Show first few LED mappings
    line = config.lines[0]
    sorted_leds = sorted(line.leds, key=lambda l: l.index)
    print(f"  First 5 LEDs:")
    for led in sorted_leds[:5]:
        print(f"    index={led.index:3d}  →  ({led.x},{led.y})")


def generate_multi_and_save(args):
    """Generate multi-panel config."""
    panel_size = args.generate_multi
    pw, ph = map(int, panel_size.split("x"))
    grid = args.grid or "2x2"
    gc, gr = map(int, grid.split("x"))

    gpios = [int(g) for g in args.gpios.split(",")]
    brightness = args.brightness if args.brightness is not None else 1.0

    print(f"Generating multi-panel config: {gc}x{gr} panels of {pw}x{ph}")
    print(f"  GPIOs: {gpios}")

    config = generate_multi_panel_config(pw, ph, cols=gc, rows=gr,
                                         gpio_pins=gpios, brightness=brightness)

    output = args.output or f"ws2812_multi_{gc*gr}x_{pw}x{ph}.json"
    save_config(config, output)
    print(f"  Saved: {output}")
    print(f"  Total: {config.width}x{config.height}, "
          f"{config.num_lines} lines, {config.total_leds} LEDs")


def main():
    parser = argparse.ArgumentParser(
        description="WS2812B LED matrix output (config-driven)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    parser.add_argument("image", nargs="?", help="Input image file")
    parser.add_argument("--config", help="WS2812B JSON config file (REQUIRED for image processing)")
    parser.add_argument("--palette", type=int, default=16, help="Palette colors (default: 16)")
    parser.add_argument("--brightness", type=float, help="Override brightness 0.0-1.0")

    # Config generation
    parser.add_argument("--generate", metavar="WxH",
                        help="Generate serpentine config, e.g. 32x32")
    parser.add_argument("--generate-multi", metavar="PxQ",
                        help="Generate multi-panel config, e.g. 8x8 (panel size)")
    parser.add_argument("--grid", metavar="CxR",
                        help="Panel grid layout for --generate-multi, e.g. 2x2")
    parser.add_argument("--gpio", type=int, default=18,
                        help="GPIO pin for --generate (default: 18)")
    parser.add_argument("--gpios", help="Comma-separated GPIOs for --generate-multi")
    parser.add_argument("--corner", default="top-left",
                        choices=["top-left", "top-right", "bottom-left", "bottom-right"],
                        help="Start corner for --generate (default: top-left)")
    parser.add_argument("--output", help="Output file for config generation")

    args = parser.parse_args()

    # Config generation mode
    if args.generate:
        generate_and_save(args)
        return

    if args.generate_multi:
        if not args.gpios:
            print("Error: --generate-multi requires --gpios (comma-separated GPIO list)")
            sys.exit(1)
        generate_multi_and_save(args)
        return

    # Image processing mode
    if not args.image:
        parser.print_help()
        print("\nError: provide an image file, or use --generate to create a config")
        sys.exit(1)

    if not args.config:
        print("Error: --config is required for image processing")
        print("  Use --generate WxH to create a config file first")
        sys.exit(1)

    if not os.path.exists(args.image):
        print(f"Error: image not found: {args.image}")
        sys.exit(1)

    if not os.path.exists(args.config):
        print(f"Error: config not found: {args.config}")
        sys.exit(1)

    process_image(args.image, args.config, args.palette, args.brightness)


if __name__ == "__main__":
    main()
