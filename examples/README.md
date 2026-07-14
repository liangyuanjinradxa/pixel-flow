# Example Images

Five copyright-free images for testing the pixelizer pipeline.
Sourced from [Lorem Picsum](https://picsum.photos) (backed by Unsplash).
Licensed under the [Unsplash License](https://unsplash.com/license) —
free for commercial and non-commercial use, no attribution required.

| File | Dimensions | Source |
|------|-----------|--------|
| `landscape.jpg` | 800×600 | picsum.photos/seed/mountain |
| `portrait.jpg` | 600×800 | picsum.photos/seed/portrait |
| `animal.jpg` | 800×600 | picsum.photos/seed/animal |
| `architecture.jpg` | 800×600 | picsum.photos/seed/arch |
| `abstract.jpg` | 800×600 | picsum.photos/seed/abstract |

## Usage

```python
from pixelizer import load_image, pixelize

img = load_image("examples/landscape.jpg")
result = pixelize(img, palette_size=16, matrix=(22, 101))
result.to_pil().save("pixel_landscape.png")
```

Or batch process all examples:

```bash
python3 batch_pixelize.py
```

## Output

The `output/` directory contains pixelized versions at multiple matrix sizes:

- `{name}_k16_32x32.png` — 32×32 (detailed)
- `{name}_k16_16x16.png` — 16×16
- `{name}_k16_8x8.png` — 8×8 (minimalist)
- `{name}_k16_8x16.png` — 8×16 (non-square)
