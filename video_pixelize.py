#!/usr/bin/python3
"""
Video frame-by-frame pixelizer for LED matrix display.

Pipes video through ffmpeg → RGB frames → K-Means palette + Floyd-Steinberg
dither → PNG frames with grid overlay + compact hex matrix JSON.

Usage:
    python3 video_pixelize.py input.mp4                     # default: 32×32, 15fps
    python3 video_pixelize.py input.mp4 --size 16x16 --fps 10
    python3 video_pixelize.py input.mp4 --limit 50          # first 50 frames only
    python3 video_pixelize.py input.mp4 --bw                 # black/white mode (k=2)

Output:
    frames/           # Individual PNGs with grid overlay
    frames_native/    # Native 1:1 pixel PNGs
    frames.json       # All frames as hex matrix arrays (compact, ~3KB/frame)
"""
import sys, os, argparse, json, time, subprocess
import numpy as np
from PIL import Image

sys.path.insert(0, '/vol1/projects/pixel-flow')

PROJ = '/vol1/projects/pixel-flow'
UPSCALE = 12  # scale factor for grid PNGs
GRID_COLOR = (60, 60, 60)


def upscale_with_grid(pixels: np.ndarray, scale: int = UPSCALE) -> Image.Image:
    """NEAREST upscale + grid overlay."""
    h, w = pixels.shape[:2]
    big_h, big_w = h * scale, w * scale
    big = np.repeat(np.repeat(pixels, scale, axis=0), scale, axis=1)

    grid_mask = np.zeros((big_h, big_w), dtype=bool)
    grid_mask[::scale, :] = True
    grid_mask[:, ::scale] = True

    gc = np.array(GRID_COLOR, dtype=np.uint8)
    big[grid_mask] = (
        (big[grid_mask].astype(np.uint16) + gc.astype(np.uint16)) // 2
    ).astype(np.uint8)

    return Image.fromarray(big)


def process_video(video_path, matrix_size=(32, 32), fps=15, palette_size=16,
                  limit=None, output_dir=None, bw=False):
    """Extract frames via ffmpeg pipe, pixelize, save."""
    from pixelizer import pixelize

    rows, cols = matrix_size

    # Output directories
    if output_dir is None:
        base = os.path.splitext(os.path.basename(video_path))[0]
        output_dir = os.path.join(PROJ, 'examples', f'{base}_output')
    frames_dir = os.path.join(output_dir, 'frames')
    native_dir = os.path.join(output_dir, 'frames_native')
    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(native_dir, exist_ok=True)

    # ffmpeg: decode → scale → raw RGB pipe
    vf = f'fps={fps},scale={cols}:{rows}:flags=lanczos,format=rgb24'
    cmd = [
        'ffmpeg', '-nostdin', '-i', video_path,
        '-vf', vf,
        '-f', 'rawvideo', '-pix_fmt', 'rgb24',
        '-v', 'error', '-nostats',
        'pipe:1'
    ]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    frame_size = rows * cols * 3

    print(f'Processing "{os.path.basename(video_path)}" → {rows}×{cols} @ {fps}fps')
    if bw:
        palette_size = 2
        print(f'  Mode: black/white (k=2)')

    frames_hex = []
    frame_idx = 0
    t_start = time.time()

    while True:
        raw = proc.stdout.read(frame_size)
        if len(raw) < frame_size:
            break

        frame = np.frombuffer(raw, dtype=np.uint8).reshape((rows, cols, 3))

        t0 = time.time()
        r = pixelize(frame, palette_size=palette_size, matrix=(rows, cols))
        elapsed = time.time() - t0

        # Save grid overlay PNG
        upscale_with_grid(r.pixels).save(
            os.path.join(frames_dir, f'{frame_idx:05d}.png'))

        # Save native 1:1 PNG
        r.to_pil().save(os.path.join(native_dir, f'{frame_idx:05d}.png'))

        # Collect hex matrix
        frames_hex.append(r.to_hex_matrix())

        frame_idx += 1
        if limit and frame_idx >= limit:
            proc.stdout.close()
            proc.terminate()
            break

        if frame_idx % 100 == 0:
            elapsed_total = time.time() - t_start
            fps_actual = frame_idx / elapsed_total
            print(f'  frame {frame_idx:5d}  {elapsed:.3f}s/frame  {fps_actual:.1f} fps actual')

    proc.wait()
    total_elapsed = time.time() - t_start

    # Save frames.json
    json_path = os.path.join(output_dir, 'frames.json')
    with open(json_path, 'w') as f:
        json.dump(frames_hex, f)

    json_size = os.path.getsize(json_path)
    print(f'\nDone — {frame_idx} frames in {total_elapsed:.1f}s '
          f'({total_elapsed/frame_idx:.3f}s/frame)')
    print(f'  PNGs:     {frames_dir}/ ({frame_idx} files)')
    print(f'  Native:   {native_dir}/ ({frame_idx} files)')
    print(f'  JSON:     {json_path} ({json_size/1024:.1f} KB)')

    return output_dir


def main():
    parser = argparse.ArgumentParser(description='Video → pixel art frames for LED matrix')
    parser.add_argument('video', help='Input video file')
    parser.add_argument('--size', default='32x32', help='Matrix size (default: 32x32)')
    parser.add_argument('--fps', type=int, default=15, help='Output frame rate (default: 15)')
    parser.add_argument('--palette', type=int, default=16, help='Palette colours (default: 16)')
    parser.add_argument('--limit', type=int, help='Max frames to process')
    parser.add_argument('--bw', action='store_true', help='Black/white mode (k=2 palette)')
    parser.add_argument('--output', help='Output directory')
    args = parser.parse_args()

    if not os.path.exists(args.video):
        print(f'Error: video not found: {args.video}')
        sys.exit(1)

    rows, cols = map(int, args.size.split('x'))
    process_video(
        args.video,
        matrix_size=(rows, cols),
        fps=args.fps,
        palette_size=args.palette,
        limit=args.limit,
        output_dir=args.output,
        bw=args.bw,
    )


if __name__ == '__main__':
    main()
