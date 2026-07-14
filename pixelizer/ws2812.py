"""
WS2812B LED matrix output driven by JSON configuration files.

Configuration schema (JSON):
{
    "matrix": {"width": int, "height": int},
    "global_brightness": float,
    "lines": [
        {
            "id": int,
            "gpio": int,
            "leds": [{"index": int, "x": int, "y": int}, ...]
        },
        ...
    ]
}

Features:
  - Multiple data lines (GPIO channels), each with independent LED mapping
  - Per-LED (x, y) coordinates on the virtual pixel matrix
  - GRB byte order conversion (WS2812B native)
  - Brightness control (global + per-line override)
  - Config validation (duplicate coords, missing pixels, out-of-range)
  - Config generator for common patterns (serpentine, straight)

Backends:
  - Raw GRB bytes per line (microcontrollers, custom drivers)
  - rpi_ws281x (Raspberry Pi multi-channel GPIO)
  - WLED UDP (one packet per line / device)
  - Hex dump (serial, debugging)

Example:
    from pixelizer import pixelize, load_image
    from pixelizer.ws2812 import WS2812Output

    config = WS2812Output.load_config("ws2812_config.json")
    img = load_image("photo.jpg")
    result = pixelize(img, palette_size=16, matrix=(config.width, config.height))

    ws = WS2812Output(result, config)
    for line in ws.lines:
        grb = ws.to_grb_bytes(line_id=line.id)
        # send grb to GPIO line.gpio
"""

import json
import numpy as np
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# ──────────────────────────────────────────────
#  Config data classes
# ──────────────────────────────────────────────

@dataclass
class LEDMapping:
    """Single LED: its position on the strip and its (x, y) on the matrix."""
    index: int
    x: int
    y: int


@dataclass
class DataLine:
    """One physical data line (GPIO channel) controlling a set of LEDs."""
    id: int
    gpio: int
    leds: List[LEDMapping]
    comment: str = ""
    brightness: Optional[float] = None  # per-line override

    @property
    def num_leds(self) -> int:
        return len(self.leds)

    @property
    def coordinates(self) -> List[Tuple[int, int]]:
        """Return [(x, y), ...] in strip index order."""
        sorted_leds = sorted(self.leds, key=lambda led: led.index)
        return [(led.x, led.y) for led in sorted_leds]


@dataclass
class WS2812Config:
    """Complete WS2812B matrix configuration loaded from JSON."""
    width: int
    height: int
    lines: List[DataLine]
    global_brightness: float = 1.0
    name: str = ""

    @property
    def num_lines(self) -> int:
        return len(self.lines)

    @property
    def total_leds(self) -> int:
        return sum(line.num_leds for line in self.lines)

    @property
    def gpio_pins(self) -> List[int]:
        return [line.gpio for line in self.lines]

    def validate(self) -> List[str]:
        """Validate config, return list of warnings (empty = all good)."""
        warnings = []
        seen_coords: Dict[Tuple[int, int], str] = {}

        for line in self.lines:
            for led in line.leds:
                coord = (led.x, led.y)

                # Out of bounds check
                if led.x < 0 or led.x >= self.width:
                    warnings.append(
                        f"Line {line.id}: LED {led.index} x={led.x} out of range [0, {self.width})")
                if led.y < 0 or led.y >= self.height:
                    warnings.append(
                        f"Line {line.id}: LED {led.index} y={led.y} out of range [0, {self.height})")

                # Duplicate coordinate check
                if coord in seen_coords:
                    warnings.append(
                        f"Line {line.id}: LED {led.index} at ({led.x},{led.y}) "
                        f"duplicates {seen_coords[coord]}")
                seen_coords[coord] = f"Line {line.id} LED {led.index}"

        # Missing pixels check
        for y in range(self.height):
            for x in range(self.width):
                if (x, y) not in seen_coords:
                    warnings.append(f"No LED mapped to pixel ({x},{y})")

        return warnings

    def coordinate_map(self) -> Dict[Tuple[int, int], List[Tuple[int, int]]]:
        """Build (x, y) → [(line_id, led_index), ...] mapping.

        Returns dict where each pixel coordinate maps to all LED positions
        that display it (usually 1, but could be more for mirrored setups).
        """
        mapping: Dict[Tuple[int, int], List[Tuple[int, int]]] = {}
        for line in self.lines:
            for led in line.leds:
                coord = (led.x, led.y)
                if coord not in mapping:
                    mapping[coord] = []
                mapping[coord].append((line.id, led.index))
        return mapping


def load_config(path: str) -> WS2812Config:
    """Load WS2812B config from JSON file.

    Args:
        path: path to JSON config file

    Returns:
        WS2812Config object

    Raises:
        FileNotFoundError: if file doesn't exist
        ValueError: if config is invalid
    """
    with open(path, "r") as f:
        data = json.load(f)

    matrix = data["matrix"]
    width = matrix["width"]
    height = matrix["height"]

    global_brightness = data.get("global_brightness", 1.0)
    name = data.get("_comment", data.get("name", ""))

    lines = []
    for line_data in data["lines"]:
        leds = []
        for led_data in line_data["leds"]:
            leds.append(LEDMapping(
                index=led_data["index"],
                x=led_data["x"],
                y=led_data["y"],
            ))
        lines.append(DataLine(
            id=line_data["id"],
            gpio=line_data["gpio"],
            leds=leds,
            comment=line_data.get("comment", ""),
            brightness=line_data.get("brightness"),
        ))

    config = WS2812Config(
        width=width,
        height=height,
        lines=lines,
        global_brightness=global_brightness,
        name=name,
    )

    warnings = config.validate()
    if warnings:
        for w in warnings:
            print(f"  [WS2812 config warning] {w}")

    return config


# ──────────────────────────────────────────────
#  Config generator (common patterns)
# ──────────────────────────────────────────────

def generate_serpentine_config(
    width: int,
    height: int,
    gpio: int = 18,
    start_corner: str = "top-left",
    brightness: float = 1.0,
) -> WS2812Config:
    """Generate config for a single-panel serpentine (zigzag) matrix.

    Args:
        width: matrix width in pixels
        height: matrix height in pixels
        gpio: GPIO pin number
        start_corner: "top-left", "top-right", "bottom-left", "bottom-right"
        brightness: global brightness 0.0-1.0

    Returns:
        WS2812Config ready for use
    """
    leds = []
    idx = 0

    for row in range(height):
        # Determine physical row based on start corner
        if start_corner in ("bottom-left", "bottom-right"):
            y = height - 1 - row
        else:
            y = row

        for col in range(width):
            # Determine direction: even rows left→right, odd rows right→left
            if row % 2 == 0:
                x = col
            else:
                x = width - 1 - col

            # Flip x if starting from right
            if start_corner in ("top-right", "bottom-right"):
                x = width - 1 - x

            leds.append(LEDMapping(index=idx, x=x, y=y))
            idx += 1

    line = DataLine(id=0, gpio=gpio, leds=leds)

    return WS2812Config(
        width=width,
        height=height,
        lines=[line],
        global_brightness=brightness,
        name=f"serpentine_{width}x{height}_{start_corner}",
    )


def generate_multi_panel_config(
    panel_width: int,
    panel_height: int,
    cols: int,
    rows: int,
    gpio_pins: List[int],
    brightness: float = 1.0,
) -> WS2812Config:
    """Generate config for multi-panel matrix (each panel on its own GPIO).

    Panels are arranged in a grid. Each panel uses serpentine wiring.

    Args:
        panel_width: width of each individual panel
        panel_height: height of each individual panel
        cols: number of panel columns
        rows: number of panel rows
        gpio_pins: list of GPIO pins (one per panel, length must equal cols * rows)
        brightness: global brightness

    Returns:
        WS2812Config ready for use

    Example:
        # 4 panels of 8×8 arranged as 2×2 grid = 16×16 total
        config = generate_multi_panel_config(8, 8, cols=2, rows=2,
                                              gpio_pins=[18, 12, 13, 19])
    """
    total_panels = cols * rows
    if len(gpio_pins) < total_panels:
        raise ValueError(
            f"Need {total_panels} GPIO pins for {cols}×{rows} panels, "
            f"got {len(gpio_pins)}")

    total_width = panel_width * cols
    total_height = panel_height * rows

    lines = []
    panel_idx = 0

    for panel_row in range(rows):
        for panel_col in range(cols):
            # Panel offset in the virtual matrix
            offset_x = panel_col * panel_width
            offset_y = panel_row * panel_height

            leds = []
            idx = 0
            for r in range(panel_height):
                y = offset_y + r
                for c in range(panel_width):
                    if r % 2 == 0:
                        x = offset_x + c
                    else:
                        x = offset_x + (panel_width - 1 - c)

                    leds.append(LEDMapping(index=idx, x=x, y=y))
                    idx += 1

            lines.append(DataLine(
                id=panel_idx,
                gpio=gpio_pins[panel_idx],
                leds=leds,
                comment=f"Panel ({panel_col},{panel_row}): "
                        f"x={offset_x}-{offset_x+panel_width-1}, "
                        f"y={offset_y}-{offset_y+panel_height-1}",
            ))
            panel_idx += 1

    return WS2812Config(
        width=total_width,
        height=total_height,
        lines=lines,
        global_brightness=brightness,
        name=f"multi_panel_{cols}x{rows}_of_{panel_width}x{panel_height}",
    )


def save_config(config: WS2812Config, path: str) -> None:
    """Save WS2812Config to JSON file.

    Args:
        config: WS2812Config object
        path: output file path
    """
    data = {
        "_comment": config.name,
        "_schema_version": "1.0",
        "matrix": {"width": config.width, "height": config.height},
        "global_brightness": config.global_brightness,
        "lines": [],
    }

    for line in config.lines:
        line_data = {
            "id": line.id,
            "gpio": line.gpio,
            "comment": line.comment,
            "leds": [
                {"index": led.index, "x": led.x, "y": led.y}
                for led in sorted(line.leds, key=lambda l: l.index)
            ],
        }
        if line.brightness is not None:
            line_data["brightness"] = line.brightness
        data["lines"].append(line_data)

    with open(path, "w") as f:
        json.dump(data, f, indent=2)


# ──────────────────────────────────────────────
#  WS2812Output — pixel result → LED data
# ──────────────────────────────────────────────

class WS2812Output:
    """Convert PixelResult to WS2812B data using a config file.

    The config defines which (x, y) pixel maps to which LED on which data line.
    This class handles the RGB→GRB conversion and per-line byte extraction.

    Args:
        result: PixelResult from pixelize()
        config: WS2812Config loaded from JSON or generated programmatically
        brightness_override: override config's global brightness

    Example:
        config = load_config("ws2812_config.json")
        result = pixelize(img, matrix=(config.width, config.height))
        ws = WS2812Output(result, config)

        # Get GRB bytes for each GPIO line
        for line in config.lines:
            grb = ws.to_grb_bytes(line.id)
            print(f"GPIO {line.gpio}: {len(grb)} bytes")
    """

    def __init__(
        self,
        result,
        config: WS2812Config,
        brightness_override: Optional[float] = None,
    ):
        if result.shape != (config.height, config.width):
            raise ValueError(
                f"PixelResult shape {result.shape} doesn't match "
                f"config matrix ({config.height}, {config.width})")

        self.result = result
        self.config = config
        self._brightness = brightness_override

    @property
    def brightness(self) -> float:
        if self._brightness is not None:
            return self._brightness
        return self.config.global_brightness

    @property
    def lines(self) -> List[DataLine]:
        return self.config.lines

    def _effective_brightness(self, line: DataLine) -> float:
        """Get effective brightness for a line (per-line > global > override)."""
        if self._brightness is not None:
            return self._brightness
        if line.brightness is not None:
            return line.brightness
        return self.config.global_brightness

    def _get_line_pixels(self, line: DataLine) -> np.ndarray:
        """Extract pixels for a line's LEDs in strip order, with brightness applied.

        Returns:
            (num_leds, 3) uint8 array in RGB order, brightness-adjusted.
        """
        sorted_leds = sorted(line.leds, key=lambda led: led.index)
        brightness = self._effective_brightness(line)

        pixels = np.empty((len(sorted_leds), 3), dtype=np.float32)
        for i, led in enumerate(sorted_leds):
            # Clamp coordinates to matrix bounds
            y = min(led.y, self.result.shape[0] - 1)
            x = min(led.x, self.result.shape[1] - 1)
            pixels[i] = self.result.pixels[y, x].astype(np.float32)

        if brightness < 1.0:
            pixels *= brightness

        return np.clip(pixels, 0, 255).astype(np.uint8)

    def to_grb_bytes(self, line_id: Optional[int] = None) -> bytes:
        """Get GRB byte buffer for one or all lines.

        Args:
            line_id: specific line to get bytes for.
                     None = concatenate all lines in order.

        Returns:
            bytes in GRB order (WS2812B native format).
        """
        if line_id is not None:
            line = next((l for l in self.config.lines if l.id == line_id), None)
            if line is None:
                raise ValueError(f"No line with id={line_id}")
            rgb = self._get_line_pixels(line)
            grb = np.empty_like(rgb)
            grb[:, 0] = rgb[:, 1]  # G
            grb[:, 1] = rgb[:, 0]  # R
            grb[:, 2] = rgb[:, 2]  # B
            return grb.tobytes()

        # All lines concatenated
        parts = []
        for line in self.config.lines:
            parts.append(self.to_grb_bytes(line.id))
        return b"".join(parts)

    def to_rgb_bytes(self, line_id: Optional[int] = None) -> bytes:
        """Get RGB byte buffer for one or all lines."""
        if line_id is not None:
            line = next((l for l in self.config.lines if l.id == line_id), None)
            if line is None:
                raise ValueError(f"No line with id={line_id}")
            return self._get_line_pixels(line).tobytes()

        parts = []
        for line in self.config.lines:
            parts.append(self.to_rgb_bytes(line.id))
        return b"".join(parts)

    def to_hex_dump(self, line_id: Optional[int] = None, bytes_per_line: int = 16) -> str:
        """Generate hex dump for debugging or serial protocols.

        Args:
            line_id: specific line, or None for all lines
            bytes_per_line: bytes per output line
        """
        if line_id is not None:
            grb = self.to_grb_bytes(line_id)
            return self._format_hex_dump(grb, bytes_per_line, f"Line {line_id}")

        parts = []
        for line in self.config.lines:
            grb = self.to_grb_bytes(line.id)
            parts.append(self._format_hex_dump(grb, bytes_per_line,
                                               f"Line {line.id} (GPIO {line.gpio})"))
        return "\n".join(parts)

    @staticmethod
    def _format_hex_dump(data: bytes, bytes_per_line: int, label: str) -> str:
        lines = [f"── {label}: {len(data)} bytes ({len(data)//3} LEDs) ──"]
        for i in range(0, len(data), bytes_per_line):
            chunk = data[i:i + bytes_per_line]
            hex_str = " ".join(f"{b:02X}" for b in chunk)
            lines.append(f"  {i:04X}  {hex_str}")
        return "\n".join(lines)

    def to_rpi_ws281x(self, strips: Dict[int, object]) -> None:
        """Update rpi_ws281x PixelStrip objects (one per GPIO line).

        Args:
            strips: dict of gpio_pin → PixelStrip object

        Example:
            from rpi_ws281x import PixelStrip

            strips = {}
            for line in config.lines:
                s = PixelStrip(line.num_leds, line.gpio, 800000, 10, False, 255, 0)
                s.begin()
                strips[line.gpio] = s

            ws.to_rpi_ws281x(strips)
            for s in strips.values():
                s.show()
        """
        for line in self.config.lines:
            gpio = line.gpio
            if gpio not in strips:
                continue

            strip = strips[gpio]
            rgb = self._get_line_pixels(line)

            for i in range(len(rgb)):
                r, g, b = int(rgb[i, 0]), int(rgb[i, 1]), int(rgb[i, 2])
                color = (r << 16) | (g << 8) | b
                strip.setPixelColor(i, color)

    def to_wled_udp(self, hosts: Dict[int, str], port: int = 21324,
                    timeout: float = 1.0) -> None:
        """Send to WLED devices (one UDP packet per line/device).

        Args:
            hosts: dict of line_id → WLED device IP address
            port: UDP port (default 21324)
            timeout: socket timeout
        """
        import socket

        for line in self.config.lines:
            if line.id not in hosts:
                continue

            rgb = self._get_line_pixels(line)
            # WLED protocol: 2-byte header + RGB data
            header = bytes([2, int(timeout * 10)])
            payload = header + rgb.tobytes()

            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(timeout)
                sock.sendto(payload, (hosts[line.id], port))
                sock.close()
            except Exception as e:
                raise RuntimeError(
                    f"WLED UDP send failed for line {line.id} "
                    f"(GPIO {line.gpio}) → {hosts[line.id]}: {e}")

    def save_binary(self, path: str, format: str = "grb",
                    line_id: Optional[int] = None) -> None:
        """Save raw binary data to file.

        Args:
            path: output file path
            format: 'grb' (WS2812B native) or 'rgb'
            line_id: specific line, or None for all lines concatenated
        """
        if format == "grb":
            data = self.to_grb_bytes(line_id)
        elif format == "rgb":
            data = self.to_rgb_bytes(line_id)
        else:
            raise ValueError(f"Invalid format: {format}")

        with open(path, "wb") as f:
            f.write(data)

    def validate_mapping(self) -> Dict[str, any]:
        """Validate that pixel result covers all configured LED positions.

        Returns:
            dict with 'covered', 'missing', 'unmapped' pixel counts
        """
        coord_map = self.config.coordinate_map()
        h, w = self.result.shape

        covered = 0
        missing = []

        for (x, y) in coord_map:
            if 0 <= x < w and 0 <= y < h:
                covered += 1
            else:
                missing.append((x, y))

        total_matrix = h * w
        unmapped = total_matrix - len(coord_map)

        return {
            "covered": covered,
            "missing": missing,
            "unmapped_pixels": unmapped,
            "total_leds": self.config.total_leds,
            "total_matrix_pixels": total_matrix,
        }

    def __repr__(self) -> str:
        return (
            f"WS2812Output({self.config.width}x{self.config.height}, "
            f"{self.config.num_lines} lines, "
            f"{self.config.total_leds} LEDs, "
            f"brightness={self.brightness:.2f})"
        )


# ──────────────────────────────────────────────
#  Convenience
# ──────────────────────────────────────────────

def pixelize_for_ws2812(
    image: np.ndarray,
    config: WS2812Config,
    palette_size: int = 16,
    brightness_override: Optional[float] = None,
    **kwargs,
) -> WS2812Output:
    """One-shot: pixelize image for a WS2812B config.

    Args:
        image: (H, W, 3) uint8 RGB array
        config: WS2812Config defining the LED matrix layout
        palette_size: number of palette colors
        brightness_override: override config brightness
        **kwargs: passed to Pixelizer

    Returns:
        WS2812Output ready for hardware output
    """
    from pixelizer import pixelize

    result = pixelize(
        image,
        palette_size=palette_size,
        matrix=(config.height, config.width),
        **kwargs,
    )
    return WS2812Output(result, config, brightness_override)
