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
result = pixelize(img, palette_size=16, matrix=(22, 101))
result.to_pil().save('output.png')
print(result.to_hex_matrix()[0][:3])  # ['#E0DDD8', '#C1C0BA', ...]
"
```

## 发送到 RP2350 Zephyr 固件

Zephyr 固件打开了 USB CDC，所以更换图片或视频不需要每次重刷固件。先刷入
`firmware/zephyr_ws2812_logo`，之后直接通过 USB 串口发送像素化后的 22x101
帧。视频默认使用 `8bit palette index + RLE` 压缩传输，固件端解压后进入
帧缓存播放；图片仍按单帧 RGB 发送：

### 本地 GUI

```bash
python3 pixel_flow_gui.py
```

打开 `http://127.0.0.1:8765` 后，上传图片或视频。GUI 会自动生成 22x101
像素预览；视频会先压缩成 `.pfvs` 缓存。媒体库里可以先点“预览”在网页
模拟矩阵播放效果，确认后再点“播放”或“循环”发送到设备。默认亮度仍是 3%，
端口可选自动发现或手动指定。图片上传支持常见位图格式和 SVG；透明背景会按
LED 未点亮处理为黑色。

### Agent 事件桥

`pixel_agent_bridge.py` 可以把 Codex 或其它本地 Agent 的状态事件映射成
22x101 状态动画，并通过 USB CDC 发到矩阵屏：

```bash
# 当前 Codex/脚本发一个状态事件；接着设备时去掉 --dry-run
python3 pixel_agent_bridge.py event thinking \
  --message "codex is reading files" \
  --source codex \
  --dry-run \
  --preview-out output/codex-thinking.gif

# 带进度的执行状态
python3 pixel_agent_bridge.py event running \
  --progress 45 \
  --message "running tests" \
  --device-port auto \
  --brightness 3

# 本地 HTTP bridge，供 GUI、浏览器插件或 Agent hook 调用
python3 pixel_agent_bridge.py serve \
  --host 127.0.0.1 \
  --http-port 8787 \
  --device-port auto \
  --brightness 3
```

HTTP 事件入口是 `POST http://127.0.0.1:8787/event`，JSON 示例：

```json
{"status":"running","progress":45,"message":"running tests","source":"codex"}
```

目前内置状态包括 `idle`、`thinking`、`running`、`done`、`error`、`waiting`。
固件端会循环播放当前 Agent 状态，直到收到下一个状态、媒体帧或清屏命令。
状态画面最下面两行保留给限额提示：倒数第二行显示 5 小时窗口剩余额度，最后一行
显示周窗口剩余额度。进度条数据默认来自 Codex app-server 的
`account/rateLimits/read` 快照，并读取 `rateLimitsByLimitId.codex`；这是 Codex
UI/statusline 同源的账户限额数据。`codex_bengalfox`/`GPT-5.3-Codex-Spark`
这类内部模型 bucket 会被忽略。没有限额数据时底部两行保持为空。

Codex 可以用 `codex_agent_event.py` 包装关键命令，自动把命令生命周期映射成
屏幕事件：

```bash
# 发一个普通状态事件
python3 codex_agent_event.py notify thinking --message "reading files"

# 跑命令时自动发送 tool_start；成功发 tool_end，失败发 error
python3 codex_agent_event.py run --message "unit tests" -- python3 tests/run.py
```

默认事件地址是 `http://127.0.0.1:8787/event`。如果 bridge 没开，事件发送会静默
降级，不影响原命令；要验证事件链路本身时再加 `--strict-events`。
当前机器的 Codex `notify` 已接入 `/Users/xiangzelong/.codex/pixel_flow_notify.py`，
每个 turn 结束时会保留原有桌面通知，并额外发送一个 `codex.notify` 事件。

如果想让屏幕更接近真实 Agent 动作，可以启动旁路监控器。它会 tail 当前最新的
Codex session JSONL，将工具调用、工具结果、最终回复等事件自动映射到矩阵状态：

```bash
# quota 数据源；如果已经有同端口 app-server，可跳过
codex app-server --listen ws://127.0.0.1:8791

python3 pixel_agent_monitor.py \
  --quota-source app-server \
  --app-server-url ws://127.0.0.1:8791
```

监控器默认从最新 session 文件末尾开始，不回放历史。它会忽略
`codex_agent_event.py` 和 bridge 自己的状态发送命令，避免形成自激循环。
当状态进入 `done` 后，监控器默认保留完成画面约 3 秒，然后发送 `idle`；
可用 `--idle-after-done` 调整这个时间。
同时它会定期从 app-server 读取 `primary.usedPercent` 并转换成
`100 - usedPercent` 作为 5 小时剩余额度，读取 `secondary.usedPercent` 并转换成
周剩余额度，然后随每次状态事件一起发送给设备。只有在
明确传入 `--quota-source session` 时才回退到 session JSONL 里的
`token_count.rate_limits`。

### 命令行

```bash
# 图片 -> 发送一帧，保持显示
python3 stream_zephyr_media.py image /path/to/image.png --brightness 3

# 视频 -> 推荐先离线压缩成缓存，再播放缓存；palette 可设 2..256
python3 stream_zephyr_media.py encode-video /path/to/video.mp4 /tmp/video_22x101.pfvs \
  --fps 24 --palette 16
python3 stream_zephyr_media.py play-cache /tmp/video_22x101.pfvs --brightness 3

# 快速试片时也可以边转码边压缩传输，但长视频更容易受主机端转码抖动影响
python3 stream_zephyr_media.py video /path/to/video.mp4 \
  --fps 15 --palette 16 --brightness 3

# 兼容旧固件或做对比时，可退回未压缩 RGB 帧
python3 stream_zephyr_media.py video /path/to/video.mp4 \
  --fps 15 --palette 16 --brightness 3 --raw-rgb

# 清掉 USB 下发帧，回到固件内置动画
python3 stream_zephyr_media.py clear

# 让新固件进入 BOOTSEL，方便下次重刷固件
python3 stream_zephyr_media.py bootloader
```

如果自动端口选错，可以显式指定：

```bash
python3 stream_zephyr_media.py image /path/to/image.png \
  --port /dev/cu.usbmodem133301 --brightness 3
```

也可以把图片或视频像素化后，导出为 Zephyr 固件使用的
`generated_frames.h`。这条路径会把媒体内置进固件，因此导出后需要重新构建
并刷入；没有导出帧时，固件回退到内置 logo 旋转动画。

```bash
# 图片 -> 单帧固件数据
python3 export_zephyr_media.py image /path/to/image.png \
  --output firmware/zephyr_ws2812_logo/src/generated_frames.h \
  --preview-dir examples/firmware_preview

# 视频 -> 像素视频固件数据，建议先限制帧数控制固件大小
python3 export_zephyr_media.py video /path/to/video.mp4 \
  --fps 15 --limit 120 \
  --output firmware/zephyr_ws2812_logo/src/generated_frames.h \
  --preview-dir examples/firmware_preview

# 旧的视频像素化入口也可以同时导出 Zephyr 头文件
python3 video_pixelize.py /path/to/video.mp4 \
  --fps 15 --limit 120 \
  --zephyr-header firmware/zephyr_ws2812_logo/src/generated_frames.h
```

导出后重新构建并刷入 Zephyr 固件：

```bash
cd /Users/xiangzelong/Dev/zephyr-rp2040
source .venv/bin/activate
west build -p always -b rpi_pico2/rp2350a/m33 \
  -d /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo/build \
  /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo
picotool load -x /Users/xiangzelong/Dev/pixel-flow/firmware/zephyr_ws2812_logo/build/zephyr/zephyr.uf2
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
    matrix=(22, 101),    # 输出矩阵 (rows, cols)，可非正方形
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
| `(22, 101)` | 22×101 横向长屏 |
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
- 视频支持：通过 `ffmpeg` 管道逐帧像素化，可输出 PNG、JSON 或 Zephyr 头文件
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
