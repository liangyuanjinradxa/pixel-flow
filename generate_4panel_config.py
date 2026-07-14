#!/usr/bin/env python3
"""Generate WS2812B config for 4× (8×32) vertical panels → 32×32 total."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pixelizer.ws2812 import generate_multi_panel_config, save_config

# 4 块 8 列×32 行 的面板，横向排列 → 总矩阵 32×32
# 每块面板一根数据线，共 4 个 GPIO
config = generate_multi_panel_config(
    panel_width=8,    # 每块面板 8 列
    panel_height=32,  # 每块面板 32 行
    cols=4,           # 横向 4 块
    rows=1,           # 纵向 1 块（单行排列）
    gpio_pins=[18, 12, 13, 19],  # 4 个 GPIO 引脚
    brightness=0.8,
)

output = Path(__file__).resolve().parent / "examples" / "ws2812_config_4x_8x32.json"
save_config(config, str(output))

print(f"Config saved: {output}")
print(f"  Matrix: {config.width}x{config.height}")
print(f"  Panels: {config.num_lines} lines")
for line in config.lines:
    print(f"    Line {line.id} (GPIO {line.gpio}): {line.num_leds} LEDs "
          f"→ x={line.leds[0].x}-{line.leds[-1].x if line.leds else '?'}, "
          f"y={line.leds[0].y}-{line.leds[-1].y if line.leds else '?'}")
print(f"  Total LEDs: {config.total_leds}")

warnings = config.validate()
if warnings:
    print(f"\n  Warnings ({len(warnings)}):")
    for w in warnings:
        print(f"    {w}")
else:
    print("  Validation: OK")
