# Pixel Flow Zephyr WS2812 logo firmware

This Zephyr app drives the 22x101 WS2812 matrix from RP2350/RP2354 GP28 and
shows the green X logo from the previous MicroPython test.

Current overlay defaults:

- Board target: `rpi_pico2/rp2350a/m33`
- Data pin: GP28 via PIO0
- Matrix: 22x101, 2222 LEDs
- Layout: single chained 101x22 matrix, top-left origin, serpentine rows
- Brightness: 3 percent
- Serial: UART0 console plus USB CDC ACM runtime serial
- USB media stream: accept 101x22 RGB image frames and indexed-RLE compressed
  video frames from `stream_zephyr_media.py` without reflashing
- Media playback: if `src/generated_frames.h` contains exported frames, loop
  those frames at the generated frame period
- Fallback animation: upright logo, accelerate rotation for 10 seconds, stop
  upright, repeat

Matrix wiring and animation parameters live in:

```text
firmware/zephyr_ws2812_logo/boards/rpi_pico2_rp2350a_m33.overlay
```

Useful overlay fields:

- `brightness-percent`: LED brightness percentage.
- `start-corner`: `0=top-left`, `1=top-right`, `2=bottom-left`,
  `3=bottom-right`.
- `tile-width`, `tile-height`: physical panel size.
- `tile-columns`, `tile-rows`: physical panel arrangement.
- `tile-serpentine`: present for zig-zag rows inside each panel; remove for
  progressive rows.
- `tile-chain-serpentine`: present if panel order reverses on every odd tile
  row.
- `startup-test-ms`: duration of each startup reachability test frame; set to
  `0` to skip the test.
- `spin-ms`, `hold-ms`, `target-frame-ms`, `total-rotations`: animation timing.

After this firmware is flashed once, send new images or videos over USB CDC
without rebuilding:

```sh
cd /Users/xiangzelong/Dev/pixel-flow

python3 stream_zephyr_media.py image /path/to/image.png --brightness 3
python3 stream_zephyr_media.py encode-video /path/to/video.mp4 /tmp/video_22x101.pfvs \
  --fps 24 --palette 16
python3 stream_zephyr_media.py play-cache /tmp/video_22x101.pfvs --brightness 3
python3 stream_zephyr_media.py clear
python3 stream_zephyr_media.py bootloader
```

The video stream protocol sends logical row-major indexed-RLE frames: a per-frame
RGB palette plus run-length encoded palette indices. The firmware decodes each
compressed frame into its playback queue, then applies the devicetree matrix
layout and packet brightness when sending pixels to the WS2812 strip. The
`.pfvs` cache stores those compressed frames ahead of time, so playback avoids
host-side video decode and K-Means jitter. Use `video --raw-rgb` to send legacy
uncompressed RGB frames.
`bootloader` requests a reboot into BOOTSEL mode, so future firmware reflashes
do not require pressing the BOOTSEL button after this firmware is installed.

Generate built-in firmware frames from an image or video:

```sh
cd /Users/xiangzelong/Dev/pixel-flow

python3 export_zephyr_media.py image /path/to/image.png \
  --output firmware/zephyr_ws2812_logo/src/generated_frames.h

python3 export_zephyr_media.py video /path/to/video.mp4 \
  --fps 15 --limit 120 \
  --output firmware/zephyr_ws2812_logo/src/generated_frames.h
```

`generated_frames.h` also stores logical 101x22 RGB frames. Rebuild and reflash
after updating this header.

USB CDC is enabled at boot as `cdc_acm_uart0`, while the board UART0 remains
the Zephyr console. On macOS the USB CDC port should show up as
`/dev/cu.usbmodem*` after the firmware starts.

Build from the existing Zephyr workspace:

```sh
cd /Users/xiangzelong/Dev/zephyr-rp2040
source .venv/bin/activate
west build -b rpi_pico2/rp2350a/m33 \
  -d /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo/build \
  /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo
```

Flash with UF2 after the board is in bootloader mode:

```sh
picotool load -x /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo/build/zephyr/zephyr.uf2
```
