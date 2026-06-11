#!/usr/bin/env python3
"""
Emoji → pixel art converter for LED matrix display.

Downloads vector-quality emoji glyphs from Twitter's open-source
twemoji CDN (CC-BY 4.0), then runs through Pixelizer pipeline
with Floyd-Steinberg dithering. Every output includes grid overlay.

Usage:
    python3 emoji_pixelize.py                        # all built-in emojis
    python3 emoji_pixelize.py --emoji 😀 🔥 💀        # specific emojis
    python3 emoji_pixelize.py --size 16x16           # single matrix size
    python3 emoji_pixelize.py --list                 # show available emojis

Cache: emoji PNGs cached in examples/emoji_cache/ (100 emojis ≈ 80 KB)
"""
import sys, os, argparse, json, hashlib, time
import urllib.request
import numpy as np
from PIL import Image

sys.path.insert(0, '/vol1/projects/pixel-flow')

PROJ = '/vol1/projects/pixel-flow'
CACHE_DIR = os.path.join(PROJ, 'examples', 'emoji_cache')
OUT_DIR = os.path.join(PROJ, 'examples', 'emoji_output')
TWEMOJI_BASE = 'https://cdn.jsdelivr.net/gh/twitter/twemoji@latest/assets/72x72'

MATRIX_SIZES = [(32, 32), (16, 16), (8, 8)]
PALETTE = 16
UPSCALE = 20
GRID_COLOR = (60, 60, 60)

os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)

# ── Built-in emoji set (curated for LED matrix display) ──

BUILTIN = {
    # Smileys
    '😀': 'grinning',
    '😂': 'joy',
    '🤣': 'rolling',
    '😍': 'heart_eyes',
    '😎': 'sunglasses',
    '🤩': 'star_struck',
    '🥳': 'partying',
    '😱': 'scream',
    '🤯': 'exploding_head',
    '🥺': 'pleading',
    '😴': 'sleeping',
    '🤖': 'robot',
    '👻': 'ghost',
    '👾': 'space_invader',
    '💀': 'skull',
    # Hearts
    '❤️': 'red_heart',
    '💔': 'broken_heart',
    '💖': 'sparkling_heart',
    '🖤': 'black_heart',
    # Nature
    '🔥': 'fire',
    '⭐': 'star',
    '🌈': 'rainbow',
    '🌙': 'crescent_moon',
    '⚡': 'lightning',
    '💧': 'droplet',
    '🌻': 'sunflower',
    '🍀': 'clover',
    # Objects
    '🎵': 'music_note',
    '🎮': 'gamepad',
    '💡': 'lightbulb',
    '🔑': 'key',
    '🎯': 'bullseye',
    '📷': 'camera',
    # Success/Error indicators
    '✅': 'checkmark',
    '❌': 'cross',
    '⚠️': 'warning',
    '🚫': 'prohibited',
}


def emoji_codepoint(emoji: str) -> str:
    """Convert emoji to twemoji filename stem (skip fe0f variation selectors)."""
    cp = '-'.join(f'{ord(c):x}' for c in emoji if ord(c) != 0xfe0f)
    return cp


def cache_path(emoji: str) -> str:
    return os.path.join(CACHE_DIR, f'{emoji_codepoint(emoji)}.png')


def download_emoji(emoji: str) -> str:
    """Download emoji from twemoji CDN, cache locally. Returns local path."""
    path = cache_path(emoji)
    if os.path.exists(path):
        return path

    cp = emoji_codepoint(emoji)
    url = f'{TWEMOJI_BASE}/{cp}.png'
    try:
        data = urllib.request.urlopen(url, timeout=15).read()
        with open(path, 'wb') as f:
            f.write(data)
        return path
    except Exception as e:
        print(f'  ⚠ {emoji} ({cp}): download failed — {e}', file=sys.stderr)
        return None


def upscale_with_grid(pixels: np.ndarray, scale: int = UPSCALE) -> Image.Image:
    """NEAREST upscale + grid overlay. Same logic as PixelResult.to_pil_grid."""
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


def find_content_bounds(img_np: np.ndarray, bg_color=(255, 255, 255), threshold=30) -> tuple:
    """Find tight bounding box of non-background pixels.

    Returns (y0, x0, y1, x1) or None if image is all background.
    """
    mask = np.any(np.abs(img_np.astype(int) - np.array(bg_color)) > threshold, axis=2)
    rows = np.any(mask, axis=1)
    cols = np.any(mask, axis=0)
    if not rows.any() or not cols.any():
        return None
    y0, y1 = np.where(rows)[0][[0, -1]]
    x0, x1 = np.where(cols)[0][[0, -1]]
    return y0, x0, y1, x1


def fit_to_matrix(img_np: np.ndarray, rows: int, cols: int, pad: int = 1,
                  bg_color=(255, 255, 255)) -> np.ndarray:
    """Scale content to fill target matrix, preserving aspect ratio.

    1. Detect content bounds
    2. Crop to content
    3. Scale to fit within (rows-pad*2, cols-pad*2) preserving aspect
    4. Center on white canvas of target matrix size

    If no content found, returns white canvas.
    """
    bounds = find_content_bounds(img_np, bg_color)
    if bounds is None:
        return np.full((rows, cols, 3), bg_color, dtype=np.uint8)

    y0, x0, y1, x1 = bounds
    content = img_np[y0:y1+1, x0:x1+1]
    ch, cw = content.shape[:2]

    if ch == 0 or cw == 0:
        return np.full((rows, cols, 3), bg_color, dtype=np.uint8)

    # Available space (with padding)
    avail_h = rows - pad * 2
    avail_w = cols - pad * 2

    # Scale to fit within available space, preserve aspect ratio
    scale = min(avail_h / ch, avail_w / cw)
    new_h = max(1, int(ch * scale))
    new_w = max(1, int(cw * scale))

    # Resize content
    content_pil = Image.fromarray(content)
    content_pil = content_pil.resize((new_w, new_h), Image.LANCZOS)
    content_scaled = np.array(content_pil)

    # Center on target canvas
    canvas = np.full((rows, cols, 3), bg_color, dtype=np.uint8)
    off_y = (rows - new_h) // 2
    off_x = (cols - new_w) // 2
    canvas[off_y:off_y+new_h, off_x:off_x+new_w] = content_scaled

    return canvas


def pixelize_emoji(emoji: str, emoji_name: str, matrix_sizes=None):
    """Download emoji → auto-crop → scale to fill → pixelize → grid overlay."""
    if matrix_sizes is None:
        matrix_sizes = MATRIX_SIZES

    path = download_emoji(emoji)
    if path is None:
        return

    from pixelizer import pixelize

    # Load + composite onto white background
    img = Image.open(path)
    if img.mode == 'P':
        img = img.convert('RGBA')
    elif img.mode != 'RGBA':
        img = img.convert('RGBA')
    bg = Image.new('RGB', img.size, (255, 255, 255))
    bg.paste(img, mask=img.split()[3] if img.mode == 'RGBA' else None)
    img_np = np.array(bg)

    name = emoji_name or emoji_codepoint(emoji)

    for rows, cols in matrix_sizes:
        t0 = time.time()

        # Adaptive padding: 1px for 16+, 0px for tiny matrices
        pad = 1 if min(rows, cols) >= 16 else 0

        # Step 1: auto-crop + scale to fill target matrix
        fitted = fit_to_matrix(img_np, rows, cols, pad=pad)

        # Step 2: pixelize (K-Means palette + Floyd-Steinberg dither)
        r = pixelize(fitted, palette_size=PALETTE, matrix=(rows, cols))
        elapsed = time.time() - t0

        stem = f'{name}_{rows}x{cols}'

        # Grid overlay (main output)
        upscale_with_grid(r.pixels).save(os.path.join(OUT_DIR, f'{stem}_grid.png'))

        # Native 1:1
        r.to_pil().save(os.path.join(OUT_DIR, f'{stem}.png'))

        print(f'  {emoji} {stem:30s} {elapsed:.2f}s')


def main():
    parser = argparse.ArgumentParser(description='Emoji → pixel art for LED matrix')
    parser.add_argument('--emoji', nargs='+', help='Specific emoji characters')
    parser.add_argument('--size', help='Matrix size, e.g. 16x16')
    parser.add_argument('--list', action='store_true', help='List built-in emojis')
    args = parser.parse_args()

    if args.list:
        for emoji, name in BUILTIN.items():
            print(f'  {emoji}  {name}')
        return

    sizes = MATRIX_SIZES
    if args.size:
        r, c = map(int, args.size.split('x'))
        sizes = [(r, c)]

    if args.emoji:
        items = [(e, emoji_codepoint(e)) for e in args.emoji]
    else:
        items = list(BUILTIN.items())

    n = len(items)
    print(f'Pixelizing {n} emoji(s) at {len(sizes)} size(s) → {OUT_DIR}/\n')

    total = 0
    for emoji, name in items:
        pixelize_emoji(emoji, name, sizes)
        total += 1

    pngs = [f for f in os.listdir(OUT_DIR) if f.endswith('.png')]
    print(f'\nDone — {len(pngs)} PNGs in {OUT_DIR}/')


if __name__ == '__main__':
    main()
