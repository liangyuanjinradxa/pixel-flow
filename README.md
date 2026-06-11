# PixelFlow — Image/Video → Pixel Art Pipeline

将任意图片/视频转换为像素风格化输出，支持任意大小的 RGB 矩阵（正方形、非正方形、单行、单列）。

## 快速上手

```bash
# 1. 进入项目
cd /vol1/1000/projects/pixel-flow

# 2. 跑自测（验证环境）
python3 run_test.py

# 3. 一行代码像素化
python3 -c "
from pixelizer import load_image, pixelize
img = load_image('your_photo.jpg')
result = pixelize(img, palette_size=16, matrix=(32, 32))
result.to_pil().save('output.png')
print(result.to_hex_matrix()[0][:3])  # ['#E0DDD8', '#C1C0BA', ...]
"
```

## 依赖

全部通过 apt 安装，零 pip：

```bash
sudo apt install python3-numpy python3-pillow python3-numba python3-imageio ffmpeg
```

| 包 | 用途 | 版本 |
|---|---|---|
| numpy | 像素数组运算 | ≥1.24 |
| Pillow | 图像 I/O + 缩放 | ≥9.0 |
| numba | JIT 编译 Floyd-Steinberg / K-Means | ≥0.56 |
| imageio | 视频帧读写 | ≥2.4 |
| ffmpeg | 视频编解码 | ≥7.1 |

## API

### `Pixelizer` 类

```python
from pixelizer import Pixelizer

px = Pixelizer(
    palette_size=16,     # 调色板颜色数（K）
    matrix=(32, 32),     # 输出矩阵 (rows, cols)，可非正方形
    max_iters=20,        # K-Means 迭代上限
    seed=42,             # 随机种子（固定 = 可复现）
)

result = px.process(image_array)  # image_array: (H, W, 3) uint8
```

### `PixelResult` 对象

```python
result.pixels      # (H, W, 3) uint8 RGB 矩阵
result.palette     # (K, 3) uint8 调色板
result.indices     # (H, W) int32 每个像素的调色板索引
result.shape       # (rows, cols)
result.to_pil()    # → PIL Image
result.to_hex_matrix()  # → [['#FF0000', ...], ...]
```

### 便捷函数

```python
from pixelizer import load_image, pixelize

img = load_image("photo.jpg")           # → (H, W, 3) uint8
result = pixelize(img, palette_size=8, matrix=(16, 16))
result.to_pil().save("pixel_art.png")
```

## 矩阵尺寸

`matrix=(rows, cols)` 支持任意整数对，不仅限于正方形：

| matrix | 含义 |
|--------|------|
| `(32, 32)` | 32×32 正方形 |
| `(8, 16)` | 8 行 16 列（横条） |
| `(16, 8)` | 16 行 8 列（竖条） |
| `(1, 64)` | 1 行 64 列（光谱条） |
| `(64, 1)` | 64 行 1 列 |
| `(7, 13)` | 任意非正方形 |

## 管道内部

```
输入图片 (4096×3072)
    │
    ├─ 像素采样 (10K) → K-Means++ 聚类 → K 色调色板
    │
    ├─ LANCZOS 缩放 → 目标矩阵尺寸
    │
    └─ Floyd-Steinberg 误差扩散抖动 → RGB 量化矩阵
         │
         输出: (H, W, 3) 像素矩阵 + hex 矩阵 + PNG
```

## 运行测试

```bash
# 单元测试 (24 项)
python3 tests/run.py

# 真图自测 (8 种矩阵 × 2 调色板 = 16 组合)
python3 run_test.py
```

## 性能基准（Rock 5B+, ARM64）

| 操作 | 耗时 |
|------|------|
| 加载 4096×3072 图片 | 0.25s |
| K-Means K=8 (10K 采样) | ~1.5s |
| K-Means K=16 (10K 采样) | ~2.5s |
| Floyd-Steinberg 32×32 | ~0.3s |
| **合计 per 组合** | **~2–3s** |

## 限制与已知问题

- **ARM64 + Numba 0.56.4**: `prange` 并行会导致 segfault，已禁用（改用单线程 `range`）
- 视频支持：`imageio` + `ffmpeg` 已就绪，逐帧像素化逻辑待实现
- K-Means 固定采样 10,000 像素（`MAX_SAMPLE_PIXELS`），特大图片仍有良好加速

## 目录结构

```
pixel-flow/
├── pixelizer/
│   ├── __init__.py       # 公开 API
│   └── core.py           # K-Means + Floyd-Steinberg 核心
├── tests/
│   ├── run.py            # 纯 Python 测试跑器（无需 pytest）
│   └── test_pixelizer.py # pytest 格式（备用）
├── run_test.py           # 真图自测脚本
├── output/               # 测试输出 (PNG + hex 矩阵)
└── README.md             # 本文
```

## 许可证

MIT
