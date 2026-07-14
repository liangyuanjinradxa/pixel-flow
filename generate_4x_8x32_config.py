#!/usr/bin/env python3
"""Generate WS2812B config for a 32×32 matrix made of 4 vertical panels (8×32 each)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pixelizer.ws2812 import (
    DataLine, LEDMapping, WS2812Config,
    generate_multi_panel_config, save_config, load_config,
)

OUTPUT_PATH = "examples/ws2812_config_4x_8x32.json"


def build_config() -> WS2812Config:
    """Build 4-panel config: each panel 8 wide × 32 tall, GPIOs [18, 12, 13, 19]."""
    panel_width = 8
    panel_height = 32
    gpio_pins = [18, 12, 13, 19]

    config = generate_multi_panel_config(
        panel_width=panel_width,
        panel_height=panel_height,
        cols=4,
        rows=1,
        gpio_pins=gpio_pins,
        brightness=1.0,
    )
    config.name = "4x_8x32_vertical_panels_32x32_matrix"
    return config


def main():
    # 1. Build config
    config = build_config()
    print(f"Config: {config.name}")
    print(f"  Matrix: {config.width}×{config.height}")
    print(f"  Lines: {config.num_lines}")
    print(f"  Total LEDs: {config.total_leds}")

    # 2. Print per-panel summary
    for line in config.lines:
        coords = line.coordinates
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        print(f"  Panel {line.id} (GPIO {line.gpio}): "
              f"{line.num_leds} LEDs, "
              f"x=[{min(xs)}..{max(xs)}], y=[{min(ys)}..{max(ys)}]")

    # 3. Validate
    warnings = config.validate()
    if warnings:
        print("\nValidation warnings:")
        for w in warnings:
            print(f"  [WARN] {w}")
    else:
        print("\nValidation: OK (no warnings)")

    # 4. Save
    save_config(config, OUTPUT_PATH)
    print(f"\nSaved to {OUTPUT_PATH}")

    # 5. Reload and re-validate to confirm
    reloaded = load_config(OUTPUT_PATH)
    print(f"Reloaded: {reloaded.width}×{reloaded.height}, "
          f"{reloaded.num_lines} lines, {reloaded.total_leds} LEDs")
    reload_warnings = reloaded.validate()
    if reload_warnings:
        print("Reload validation warnings:")
        for w in reload_warnings:
            print(f"  [WARN] {w}")
    else:
        print("Reload validation: OK")


if __name__ == "__main__":
    main()
