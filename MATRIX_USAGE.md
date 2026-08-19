# Pixel Flow 32×32 LED 矩阵使用手册

从烧录固件到日常使用的完整操作指南。

## 目录

- [0. 环境与依赖](#0-环境与依赖)
- [1. 硬件接线](#1-硬件接线)
- [2. 烧录固件](#2-烧录固件)
- [3. 切换图片](#3-切换图片)
- [4. 图片旋转](#4-图片旋转)
- [5. 开关屏幕](#5-开关屏幕)
- [6. 文字显示与滚动](#6-文字显示与滚动)
- [7. 视频播放](#7-视频播放)
- [8. 常见问题](#8-常见问题)

---

## 0. 环境与依赖

### 0.1 主机端依赖（推荐 apt 安装）

```bash
sudo apt install python3-numpy python3-pillow python3-numba ffmpeg
```

| 包 | 用途 | 备注 |
|---|---|---|
| `python3-numpy` | 像素数组运算 | 必需 |
| `python3-pillow` | 图片读写 / 缩放 / 文字渲染 | 必需 |
| `python3-numba` | JIT 加速调色板量化（K-Means + Floyd-Steinberg） | 必需，没有会非常慢 |
| `ffmpeg` | 视频解码（`video` / `encode-video` 必需） | 只播放图片可不装 |

验证：

```bash
python3 -c "import numpy, PIL; print('ok')"
ffmpeg -version | head -1
```

> 无 sudo 权限时可用 pip：`pip install --user numpy pillow numba imageio-ffmpeg`。
> 注意 `imageio-ffmpeg` 装的是 ffmpeg 二进制但**不在 PATH**，脚本用 `shutil.which("ffmpeg")`
> 找不到时会报错；需把其路径加入 PATH，或设置环境变量 `FFMPEG=/path/to/ffmpeg`。

### 0.2 中文字体（可选）

中文/日文/韩文显示依赖 CJK 字体（脚本自动检测文本并加载，缺失时显示空白/方框）：

```bash
sudo apt install fonts-noto-cjk
```

---

## 1. 硬件接线

| 板子引脚 | 说明 | 接到 |
|----------|------|------|
| **GP28** | WS2812 数据输出（PIO0） | 灯带 DIN |
| **GND** | 共地 | 灯带 GND |
| **USB** | USB CDC 数据 + 供电 | 电脑 USB 口 |
| GP0 / GP1 | UART0 日志（TX/RX，可选） | USB-TTL 模块 |

矩阵配置（`firmware/zephyr_ws2812_logo/boards/rpi_pico2_rp2350a_m33.overlay`）：

- 32×32、1024 颗 LED、GP28
- 亮度默认 3%，蛇形走线
- `start-corner = 1`（**右上角起点**）：本机灯带 DIN 实际接在矩阵右侧，从右往左走线。
  若换屏/换接线导致左右镜像，改成 `0`（左上）并重新编译；上下颠倒改 `2`（左下）。

---

## 2. 烧录固件

### 2.1 编译（改过代码时）

```bash
cd /home/radxa/zephyrproject
source .venv/bin/activate
west build -b rpi_pico2/rp2350a/m33 \
  -d /home/radxa/WorkSpace/project/pixel-flow/firmware/zephyr_ws2812_logo/build \
  /home/radxa/WorkSpace/project/pixel-flow/firmware/zephyr_ws2812_logo
```

产物：`build/zephyr/zephyr.uf2`

### 2.2 进入 BOOTSEL 模式

```bash
# 方式 A：USB 命令（无需按按钮，需要固件已烧录过一次）
python3 stream_zephyr_media.py bootloader --port /dev/ttyACM0
```

```bash
# 方式 B：按住板上 BOOTSEL 按钮，同时插入 USB
```

进入后板子会挂载为 U 盘（本机是 `/media/radxa/RP2350`，旧固件可能显示 `RPI-RP2`）：

```bash
lsblk -o NAME,LABEL,MOUNTPOINT
```

### 2.3 烧录

```bash
cp /home/radxa/WorkSpace/project/pixel-flow/firmware/zephyr_ws2812_logo/build/zephyr/zephyr.uf2 /media/radxa/RP2350/
```

复制完成后板子自动重启运行新固件，约几秒后 `/dev/ttyACM0` 重新出现。

---

## 3. 切换图片

```bash
cd /home/radxa/WorkSpace/project/pixel-flow

# 显示单张图片
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2

# 循环显示（切换其他图前保持显示）
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2 --loop

# 换图：直接发另一张即可，固件自动切换
python3 stream_zephyr_media.py image cat.png --port /dev/ttyACM0 --brightness 2 --loop
```

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `input` | 必填 | 图片路径 |
| `--port` | `auto` | 串口，`/dev/ttyACM0` 或自动检测 |
| `--brightness` | 3 | 亮度百分比（0-100） |
| `--loop` | 关 | 循环发送保持显示 |
| `--hold-ms` | 1000 | 单帧停留毫秒 |
| `--palette` | 16 | 调色板颜色数 |
| `--size` | 32x32 | 矩阵尺寸（ROWSxCOLS） |
| `--no-dither` | 关 | 关闭抖动，色块更干净（32×32 上推荐） |
| `--saturate` | 1.0 | 饱和度倍率，如 1.5 更鲜艳（仅对彩色源有效） |

> 画面"偏白 / 颜色不分明"先检查源素材：**灰度图/黑白视频本身就没有色彩**，
> 加 `--saturate` 也变不出彩色。用下面的命令判断素材是否为黑白：
>
> ```bash
> ffmpeg -nostdin -ss 15 -i 视频.mp4 -frames:v 1 -v error -f image2 /tmp/c.png && \
> python3 -c "from PIL import Image; import numpy as np
> img = np.array(Image.open('/tmp/c.png').convert('RGB')).astype(int)
> mm = img.max(axis=2) - img.min(axis=2)
> print('彩色像素:', (mm>20).sum(), '/', img.shape[0]*img.shape[1])"
> ```
>
> 彩色像素数 ≈ 0 即素材是黑白。

---

## 4. 图片旋转

### 4.1 静态旋转（修正图片方向）

图片方向不对时，用 `--rotate` 90/180/270 旋转后再显示（**顺时针**方向，即相册"向右旋转"）：

```bash
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2 --rotate 90 --loop
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2 --rotate 180 --loop
```

| 参数 | 效果 |
|------|------|
| `--rotate 90` | 顺时针转 90°（向右转） |
| `--rotate 180` | 上下颠倒（正反都一样） |
| `--rotate 270` | 逆时针转 90°（即顺时针 270°） |

> 若旋转后画面呈"镜像"（左右颠倒），多半是方向理解反了：`90` 顺时针、`270` 逆时针。

### 4.2 旋转动画（图片绕中心旋转）

```bash
# 默认 36 帧 / 转，每帧 50ms（约 0.5 秒转一圈）
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2 --spin --loop

# 自定义旋转速度
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 \
    --brightness 2 \
    --spin \
    --spin-steps 24 \
    --spin-ms 30 \
    --loop

# 反向旋转（顺时针）
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 \
    --brightness 2 \
    --spin --spin-direction cw \
    --loop
```

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--spin` | 关 | 开启旋转动画 |
| `--spin-direction` | `ccw` | 旋转方向：`ccw` 逆时针（默认）/ `cw` 顺时针 |
| `--spin-steps` | 36 | 每圈帧数，越多越平滑 |
| `--spin-ms` | 50 | 每帧毫秒，越小转得越快 |

> 注意：`--spin` 和 `--rotate` 同时给时优先 `--spin`。

---

## 5. 开关屏幕

### 关闭（清屏）

```bash
python3 stream_zephyr_media.py clear --port /dev/ttyACM0
```

清屏后固件回到**内置 Logo 旋转动画**（绿色风扇图案）。

### 彻底黑屏（不显示 logo 动画）

```bash
# 生成纯黑图并循环显示
python3 -c "
from PIL import Image
Image.new('RGB', (32, 32), (0, 0, 0)).save('/tmp/black.png')
"
python3 stream_zephyr_media.py image /tmp/black.png --port /dev/ttyACM0 --brightness 2 --loop
```

### 重新打开

再发任何一张图即可：

```bash
python3 stream_zephyr_media.py image dog.png --port /dev/ttyACM0 --brightness 2 --loop
```

---

## 6. 文字显示与滚动

```bash
# 静态居中
python3 stream_zephyr_media.py text "HI" --port /dev/ttyACM0 --brightness 2 --loop

# 滚动字幕（从右滑入，从左滑出）
python3 stream_zephyr_media.py text "HELLO WORLD" \
    --port /dev/ttyACM0 --brightness 2 --scroll --loop

# 中文 + 自定义颜色/速度
python3 stream_zephyr_media.py text "你好世界" \
    --port /dev/ttyACM0 --brightness 2 \
    --scroll --font-size 16 --scroll-ms 40 --scroll-step 1 \
    --color "255,0,0" --loop
```

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--scroll` | 关 | 滚动模式 |
| `--scroll-ms` | 50 | 每帧滚动间隔，越小越快 |
| `--scroll-step` | 2 | 每帧移动像素，越大越快 |
| `--font-size` | 自动 | 字体大小 |
| `--color` | 255,255,255 | 前景色 R,G,B |
| `--offset-x/y` | 0 | 文字偏移 |

> 32×32 分辨率：中文约 2 字、英文约 4 字符。
>
> 中文字体：自动检测文本是否含中文，中文用系统 Noto Sans CJK（简体），英文用 DejaVu。若系统无中文字体，中文会显示为空白/方框，可安装 `fonts-noto-cjk`（`sudo apt install fonts-noto-cjk`）。

---

## 7. 视频播放

需要系统安装 `ffmpeg`（见 [0. 环境与依赖](#0-环境与依赖)）。

```bash
# 直接播放（边解码边压缩传输）
python3 stream_zephyr_media.py video /path/to/video.mp4 \
    --port /dev/ttyACM0 --brightness 2 --fps 15 --loop

# 高帧率 + 更高画质（30fps、64 色、关抖动，推荐组合）
python3 stream_zephyr_media.py video /path/to/video.mp4 \
    --port /dev/ttyACM0 --brightness 2 --fps 30 --palette 64 --no-dither --loop

# 预编码缓存（适合反复播放同一视频）
python3 stream_zephyr_media.py encode-video /path/to/video.mp4 /tmp/video.pfvs --fps 24
python3 stream_zephyr_media.py play-cache /tmp/video.pfvs --port /dev/ttyACM0 --brightness 2 --loop
```

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--fps` | 15 | 播放帧率；动画 24-30 更流畅，但转码压力更大 |
| `--palette` | 16 | 颜色数 2-256；**16 色在 32×32 上会明显条带/偏淡，建议 64+** |
| `--no-dither` | 关 | 关闭抖动，32×32 上避免噪点，轮廓更利 |
| `--saturate` | 1.0 | 饱和度倍率（仅对彩色源有效） |
| `--loop` | 关 | 循环播放 |
| `--brightness` | 3 | 亮度 0-100（推荐 2-5） |

> **注意事项**
>
> - **黑白源无解**：视频本身是灰度（常见于旧片源/录屏/监控），屏幕上就只能是黑白，
>   调 `--saturate` / `--palette` 都变不出彩色。判断方法见 [3. 切换图片](#3-切换图片)。
> - **画面模糊/偏白**：32×32 是硬件上限无法软件提升；把 `--palette` 提到 64-128 并
>   加 `--no-dither` 能明显改善色阶和轮廓。
> - **Ctrl+C 中断后黑屏**：正常现象，固件只播完已排队帧（约 48 帧）后就黑屏；
>   重发一次图片/视频即可恢复，不是故障。
> - **中断后 `clear` 偶尔卡住/无效**：半包中断（Ctrl+C 打断 `os.write`）会让固件停在
>   "等待残缺帧剩余字节"，短 `clear` 包会被当成残缺 payload 吃掉。已双管齐下修复：
>   固件（2026-08-19 后编译）对收不满的帧 250ms 超时自动重同步；主机 `clear`/`bootloader`
>   发送前先补 4096 字节填充，强制固件丢弃残留半包后立即命中（无需等超时）。
>   若仍遇到，把 `clear` 换成任意图片/视频命令再执行一次即可恢复。
> - **`--palette 256` 实时播放会"跑着跑着停"**：256 色 K-Means 每帧约 36ms，
>   超过 30fps 帧间隔（33ms），主机持续落后，固件队列（48 帧 ≈1.6s）耗尽即停。
>   实测：64 色 6.5ms / 128 色 13ms / 192 色 21ms 均可实时；**推荐 `--palette 192`**，
>   32×32 屏上 192 与 256 色差别不可见。坚持 256 色就先用
>   `encode-video` 预编码再 `play-cache`（播放不量化，不受实时限制）。
> - `--fps 30` 时若主机端转码跟不上（画面卡顿），先 `encode-video` 预编码成缓存再
>   `play-cache` 播放，可去掉转码抖动。

---

## 8. 常见问题

| 问题 | 解决办法 |
|------|----------|
| 屏幕没有旋转（clear 后） | 重新烧录最新固件（已修复 clear 回退动画的 bug） |
| 图片上下颠倒 / 镜像 | 用 `--rotate 180` 修正，或改 overlay 的 `start-corner` |
| 亮度太亮 / 太暗 | 调整 `--brightness`（推荐 2-5） |
| 找不到 `/dev/ttyACM0` | 确认 USB 已连接、固件已启动，`ls /dev/ttyACM*` 查看 |
| BOOTSEL 挂载点不同 | `lsblk -o NAME,LABEL,MOUNTPOINT` 查看实际挂载路径 |
| 想重新烧录但进不了 BOOTSEL | 按住 BOOTSEL 按钮插 USB（方式 B） |
| 画面偏白 / 没颜色 | 先判断源素材是否黑白（见第 3 节判断命令）；素材是灰度图则无解 |
| 画面模糊 / 条带 | 32×32 为硬件上限；`--palette 64+` 并加 `--no-dither` 最有效 |
| Ctrl+C 中断后黑屏 | 正常；重发一次图片/视频即恢复（固件队列播完会黑屏） |
| 视频报 `ffmpeg is required` | 未安装 ffmpeg 或不在 PATH，见 [0. 环境与依赖](#0-环境与依赖) |

---

## 命令速查

```bash
python3 stream_zephyr_media.py image dog.png  --brightness 2 --loop   # 显示图片
python3 stream_zephyr_media.py image dog.png  --spin --loop           # 图片旋转动画
python3 stream_zephyr_media.py image dog.png  --rotate 90 --loop      # 静态旋转
python3 stream_zephyr_media.py clear                                  # 关闭（回到 logo 动画）
python3 stream_zephyr_media.py text "HI" --loop                       # 显示文字
python3 stream_zephyr_media.py text "HELLO" --scroll --loop           # 滚动文字
python3 stream_zephyr_media.py video v.mp4 --fps 15 --loop            # 播放视频
python3 stream_zephyr_media.py video v.mp4 --fps 30 --palette 64 --no-dither --loop  # 高清播放
python3 stream_zephyr_media.py bootloader                             # 进入 BOOTSEL 烧录模式
```
