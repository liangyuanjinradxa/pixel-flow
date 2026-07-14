from machine import Pin
import math
import neopixel
import time


DATA_PIN = 28
WIDTH = 101
HEIGHT = 22
LED_COUNT = WIDTH * HEIGHT
BRIGHTNESS = 0.03

SERPENTINE = True
START_CORNER = "top-left"  # top-left, top-right, bottom-left, bottom-right

LOGO_COLOR = (120, 210, 10)
TARGET_FRAME_MS = 33
HOLD_MS = 900
SPIN_MS = 10000
TOTAL_ROTATIONS = 8

MASK_ROWS = [
    0x00000000,
    0x00000000,
    0x00000000,
    0x00000000,
    0x00000000,
    0x00E00700,
    0x01F00F80,
    0x03F00FC0,
    0x0FF81FF0,
    0x0FFC3FF0,
    0x07FE7FE0,
    0x03FFFFC0,
    0x01FFFF80,
    0x007FFE00,
    0x003E7C00,
    0x001C3800,
    0x00181800,
    0x003E7C00,
    0x007FFE00,
    0x00FFFF00,
    0x03FFFFC0,
    0x07FE7FE0,
    0x0FFC3FF0,
    0x0FF81FF0,
    0x07F00FE0,
    0x03F00FC0,
    0x01E00780,
    0x00000000,
    0x00000000,
    0x00000000,
    0x00000000,
    0x00000000,
]

np = neopixel.NeoPixel(Pin(DATA_PIN, Pin.OUT), LED_COUNT)
COLOR = tuple(int(c * BRIGHTNESS) for c in LOGO_COLOR)
BLACK = (0, 0, 0)
CX = (WIDTH - 1) * 0.5
CY = (HEIGHT - 1) * 0.5
LOGO_SIZE = 32
LOGO_CENTER = (LOGO_SIZE - 1) * 0.5
LOGO_SCALE = min(WIDTH, HEIGHT) / LOGO_SIZE
TWO_PI = math.pi * 2.0


def xy_to_index(x, y):
    row = y
    col = x

    if START_CORNER.startswith("bottom"):
        row = HEIGHT - 1 - row
    if START_CORNER.endswith("right"):
        col = WIDTH - 1 - col

    if SERPENTINE and row % 2 == 1:
        col = WIDTH - 1 - col

    return row * WIDTH + col


PIXEL_INDEX = tuple(
    tuple(xy_to_index(x, y) for x in range(WIDTH))
    for y in range(HEIGHT)
)


def mask_on(x, y):
    return (MASK_ROWS[y] & (1 << x)) != 0


LOGO_POINTS = tuple(
    ((x - LOGO_CENTER) * LOGO_SCALE, (y - LOGO_CENTER) * LOGO_SCALE)
    for y in range(LOGO_SIZE)
    for x in range(LOGO_SIZE)
    if mask_on(x, y)
)


def clear_all():
    for i in range(LED_COUNT):
        np[i] = BLACK
    np.write()


def draw_logo(angle, previous_pixels=()):
    ca = math.cos(angle)
    sa = math.sin(angle)
    current_pixels = []

    for idx in previous_pixels:
        np[idx] = BLACK

    for dx, dy in LOGO_POINTS:
        x = int(CX + dx * ca - dy * sa + 0.5)
        y = int(CY + dx * sa + dy * ca + 0.5)
        if 0 <= x < WIDTH and 0 <= y < HEIGHT:
            idx = PIXEL_INDEX[y][x]
            np[idx] = COLOR
            current_pixels.append(idx)

    np.write()
    return current_pixels


def hold_logo(duration_ms, previous_pixels=()):
    previous_pixels = draw_logo(0.0, previous_pixels)
    time.sleep_ms(duration_ms)
    return previous_pixels


def spin_once(previous_pixels=()):
    start = time.ticks_ms()
    while True:
        frame_start = time.ticks_ms()
        elapsed = time.ticks_diff(time.ticks_ms(), start)
        if elapsed >= SPIN_MS:
            break

        progress = elapsed / SPIN_MS
        angle = TWO_PI * TOTAL_ROTATIONS * progress * progress
        previous_pixels = draw_logo(angle, previous_pixels)

        frame_time = time.ticks_diff(time.ticks_ms(), frame_start)
        delay = TARGET_FRAME_MS - frame_time
        if delay > 0:
            time.sleep_ms(delay)

    return draw_logo(0.0, previous_pixels)


def main():
    clear_all()
    previous_pixels = ()
    while True:
        previous_pixels = hold_logo(HOLD_MS, previous_pixels)
        previous_pixels = spin_once(previous_pixels)
        previous_pixels = hold_logo(HOLD_MS, previous_pixels)


main()
