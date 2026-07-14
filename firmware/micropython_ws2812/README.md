# RP2350 WS2812 22x101 MicroPython Logo Animation

Target:

- Board: Raspberry Pi RP2350 / Pico 2 class board
- Data pin: GP28
- Panel: 22 x 101 WS2812, 2222 LEDs
- Brightness: 3 percent, configured as `BRIGHTNESS = 0.03`
- Animation: show the green logo, accelerate rotation for about 10 seconds, stop, repeat

## Install and Run

1. Flash the official MicroPython UF2 for the RP2350/Pico 2 board.
2. Upload the test script:

```bash
mpremote connect auto fs cp firmware/micropython_ws2812/main.py :main.py
mpremote connect auto reset
```

If `mpremote` is not installed:

```bash
python3 -m pip install mpremote
```

## What It Shows

The script loops through the logo animation:

- show the logo upright briefly
- rotate slowly at first, then faster and faster
- return to upright after about 10 seconds
- pause briefly and repeat

The default mapping assumes the first LED is at the top-left corner and rows are wired in serpentine order. Change these constants in `main.py` if needed:

```python
SERPENTINE = True
START_CORNER = "top-left"
```

Allowed `START_CORNER` values:

- `top-left`
- `top-right`
- `bottom-left`
- `bottom-right`

## Power Notes

A 22 x 101 WS2812 panel can draw high current. At 3 percent brightness, a full-white 2222 LED frame can still approach about 4 A. This test avoids long full-white fills, but the panel still needs an external 5 V supply with enough current capacity.

Connect the RP2350 board ground and LED power ground together. If the LEDs are powered at 5 V, a 3.3 V data signal from GP28 may work on short wiring, but a 74AHCT/74HCT level shifter is more reliable.
