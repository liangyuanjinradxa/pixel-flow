#!/usr/bin/env python3
"""Stream pixelized image or video frames to the Zephyr WS2812 firmware over USB CDC."""

import argparse
from dataclasses import dataclass
import glob
import os
import struct
import termios
import time
import tty
from pathlib import Path
from typing import Callable, Iterable, Iterator

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pixelizer.core import pixelize
from pixelizer.firmware import (
    FirmwareFrames,
    frame_ms_for_fps,
    image_to_firmware_frames,
    iter_video_pixel_results,
    video_to_firmware_frames,
)


MAGIC = b"PFRM"
VERSION = 1
CMD_FRAME = 1
CMD_CLEAR = 2
CMD_BOOTSEL = 3
CMD_INDEXED_RLE_FRAME = 4
CMD_AGENT_STATUS = 5
INDEXED_RLE_FORMAT_8BIT = 1
AGENT_PROGRESS_NONE = 255
AGENT_QUOTA_NONE = 255
AGENT_STATUS_IDS = {
    "idle": 0,
    "thinking": 1,
    "running": 2,
    "done": 3,
    "error": 4,
    "waiting": 5,
}

CACHE_MAGIC = b"PFVS"
CACHE_VERSION = 1
CACHE_FORMAT_INDEXED_RLE = 1
CACHE_HEADER = struct.Struct("<4sBBHHHI")
CACHE_FRAME_HEADER = struct.Struct("<I")
MAX_CACHE_PAYLOAD_LEN = 4 * 1024 * 1024


@dataclass(frozen=True)
class StreamCacheInfo:
    path: Path
    rows: int
    cols: int
    frame_ms: int
    frame_count: int
    cache_format: int = CACHE_FORMAT_INDEXED_RLE


def _matrix(text: str) -> tuple[int, int]:
    try:
        rows_text, cols_text = text.lower().split("x", 1)
        rows = int(rows_text)
        cols = int(cols_text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("matrix must look like 32x32") from exc
    if rows <= 0 or cols <= 0:
        raise argparse.ArgumentTypeError("matrix dimensions must be positive")
    return rows, cols


def _auto_port() -> str:
    patterns = [
        "/dev/cu.usbmodem*",
        "/dev/ttyACM*",
        "/dev/tty.usbmodem*",
    ]
    ports = []
    for pattern in patterns:
        ports.extend(sorted(glob.glob(pattern)))
    if not ports:
        raise RuntimeError("no USB CDC serial port found; pass --port explicitly")
    return ports[0]


class RawSerial:
    def __init__(self, port: str):
        self.port = port
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        self._old_attrs = termios.tcgetattr(self.fd)
        tty.setraw(self.fd)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        time.sleep(0.2)

    def close(self) -> None:
        if self.fd is not None:
            try:
                termios.tcsetattr(self.fd, termios.TCSANOW, self._old_attrs)
            except termios.error:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def write_all(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = os.write(self.fd, view)
            if written == 0:
                raise RuntimeError(f"serial write returned 0 bytes on {self.port}")
            view = view[written:]

    def __enter__(self) -> "RawSerial":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _checksum(payload: bytes) -> int:
    return sum(payload) & 0xFFFFFFFF


def _packet(cmd: int, brightness: int, frame_ms: int, payload: bytes = b"") -> bytes:
    header = struct.pack(
        "<4sBBBBHII",
        MAGIC,
        VERSION,
        cmd,
        brightness,
        0,
        frame_ms,
        len(payload),
        _checksum(payload),
    )
    return header + payload


def agent_status_payload(
    status: str | int,
    *,
    progress: int | None = None,
    repeat: int = 1,
    quota_5h: int | float | str | None = None,
    quota_week: int | float | str | None = None,
) -> bytes:
    if isinstance(status, str):
        key = status.strip().lower().replace("-", "_")
        if key not in AGENT_STATUS_IDS:
            allowed = ", ".join(sorted(AGENT_STATUS_IDS))
            raise ValueError(f"unsupported agent status {status!r}; expected one of {allowed}")
        status_id = AGENT_STATUS_IDS[key]
    else:
        status_id = int(status)

    if not 0 <= status_id <= max(AGENT_STATUS_IDS.values()):
        raise ValueError("agent status id out of range")

    if progress is None:
        progress_value = AGENT_PROGRESS_NONE
    else:
        progress_value = min(max(int(progress), 0), 100)

    repeat_value = min(max(int(repeat), 1), 3)

    if quota_5h is None and quota_week is None:
        return bytes((status_id, progress_value, repeat_value, 0))

    def quota_value(value: int | float | str | None) -> int:
        if value is None or value == "":
            return AGENT_QUOTA_NONE
        return min(max(int(round(float(value))), 0), 100)

    return bytes(
        (
            status_id,
            progress_value,
            repeat_value,
            0,
            quota_value(quota_5h),
            quota_value(quota_week),
        )
    )


def _indexed_rle_payload(result) -> bytes:
    palette = result.palette.astype("uint8", copy=False)
    palette_count = int(palette.shape[0])
    if not 1 <= palette_count <= 256:
        raise ValueError("indexed-RLE palette size must be between 1 and 256")

    payload = bytearray([palette_count - 1, INDEXED_RLE_FORMAT_8BIT, 0, 0])
    payload.extend(palette.tobytes(order="C"))

    indices = result.indices.reshape(-1)
    total = int(indices.shape[0])
    pos = 0
    while pos < total:
        index = int(indices[pos])
        if not 0 <= index < palette_count:
            raise ValueError(f"palette index {index} out of range")

        run_len = 1
        while (
            pos + run_len < total
            and run_len < 255
            and int(indices[pos + run_len]) == index
        ):
            run_len += 1

        payload.extend((run_len, index))
        pos += run_len

    return bytes(payload)


def _check_cache_fields(rows: int, cols: int, frame_ms: int, frame_count: int) -> None:
    if not 1 <= rows <= 0xFFFF or not 1 <= cols <= 0xFFFF:
        raise ValueError("cache matrix dimensions must fit in uint16")
    if not 0 <= frame_ms <= 0xFFFF:
        raise ValueError("cache frame_ms must fit in uint16")
    if not 0 <= frame_count <= 0xFFFFFFFF:
        raise ValueError("cache frame_count must fit in uint32")


def _write_cache_header(
    file_obj,
    *,
    rows: int,
    cols: int,
    frame_ms: int,
    frame_count: int,
    cache_format: int = CACHE_FORMAT_INDEXED_RLE,
) -> None:
    _check_cache_fields(rows, cols, frame_ms, frame_count)
    file_obj.write(
        CACHE_HEADER.pack(
            CACHE_MAGIC,
            CACHE_VERSION,
            cache_format,
            rows,
            cols,
            frame_ms,
            frame_count,
        )
    )


def _read_cache_header(file_obj, path: Path) -> StreamCacheInfo:
    raw = file_obj.read(CACHE_HEADER.size)
    if len(raw) != CACHE_HEADER.size:
        raise RuntimeError(f"{path} is not a complete Pixel Flow stream cache")

    magic, version, cache_format, rows, cols, frame_ms, frame_count = (
        CACHE_HEADER.unpack(raw)
    )
    if magic != CACHE_MAGIC:
        raise RuntimeError(f"{path} is not a Pixel Flow stream cache")
    if version != CACHE_VERSION:
        raise RuntimeError(f"unsupported stream cache version {version}")
    if cache_format != CACHE_FORMAT_INDEXED_RLE:
        raise RuntimeError(f"unsupported stream cache format {cache_format}")
    _check_cache_fields(rows, cols, frame_ms, frame_count)

    return StreamCacheInfo(
        path=path,
        rows=rows,
        cols=cols,
        frame_ms=frame_ms,
        frame_count=frame_count,
        cache_format=cache_format,
    )


def read_stream_cache_info(cache_path: str | Path) -> StreamCacheInfo:
    path = Path(cache_path)
    with path.open("rb") as file_obj:
        return _read_cache_header(file_obj, path)


def iter_stream_cache_payloads(cache_path: str | Path) -> Iterator[bytes]:
    path = Path(cache_path)
    with path.open("rb") as file_obj:
        info = _read_cache_header(file_obj, path)
        for frame_index in range(info.frame_count):
            length_raw = file_obj.read(CACHE_FRAME_HEADER.size)
            if len(length_raw) != CACHE_FRAME_HEADER.size:
                raise RuntimeError(
                    f"{path} ended before frame {frame_index} length header"
                )

            (payload_len,) = CACHE_FRAME_HEADER.unpack(length_raw)
            if payload_len == 0 or payload_len > MAX_CACHE_PAYLOAD_LEN:
                raise RuntimeError(
                    f"{path} frame {frame_index} has invalid payload length "
                    f"{payload_len}"
                )

            payload = file_obj.read(payload_len)
            if len(payload) != payload_len:
                raise RuntimeError(f"{path} ended inside frame {frame_index} payload")
            yield payload


def decode_indexed_rle_payload(
    payload: bytes,
    *,
    matrix: tuple[int, int],
) -> bytes:
    rows, cols = matrix
    pixel_count = rows * cols
    if pixel_count <= 0:
        raise ValueError("matrix dimensions must be positive")
    if len(payload) < 4:
        raise RuntimeError("indexed-RLE payload is too short")

    palette_count = payload[0] + 1
    cache_format = payload[1]
    if cache_format != INDEXED_RLE_FORMAT_8BIT or payload[2] != 0 or payload[3] != 0:
        raise RuntimeError("unsupported indexed-RLE payload format")

    palette_offset = 4
    palette_bytes = palette_count * 3
    runs_offset = palette_offset + palette_bytes
    if len(payload) < runs_offset:
        raise RuntimeError("indexed-RLE payload palette is truncated")

    rgb = bytearray(pixel_count * 3)
    pixel_index = 0
    pos = runs_offset
    while pos + 1 < len(payload):
        run_len = payload[pos]
        palette_index = payload[pos + 1]
        pos += 2
        if run_len == 0:
            raise RuntimeError("indexed-RLE run length cannot be zero")
        if palette_index >= palette_count:
            raise RuntimeError("indexed-RLE palette index out of range")
        if pixel_index + run_len > pixel_count:
            raise RuntimeError("indexed-RLE payload has too many pixels")

        color_offset = palette_offset + palette_index * 3
        color = payload[color_offset:color_offset + 3]
        for _ in range(run_len):
            out_offset = pixel_index * 3
            rgb[out_offset:out_offset + 3] = color
            pixel_index += 1

    if pos != len(payload):
        raise RuntimeError("indexed-RLE payload has a dangling run byte")
    if pixel_index != pixel_count:
        raise RuntimeError("indexed-RLE payload has too few pixels")
    return bytes(rgb)


def iter_stream_cache_rgb_frames(cache_path: str | Path) -> Iterator[bytes]:
    info = read_stream_cache_info(cache_path)
    matrix = (info.rows, info.cols)
    for payload in iter_stream_cache_payloads(cache_path):
        yield decode_indexed_rle_payload(payload, matrix=matrix)


def write_stream_cache_payloads(
    cache_path: str | Path,
    *,
    matrix: tuple[int, int],
    frame_ms: int,
    payloads: Iterable[bytes],
    progress_every: int = 0,
    progress_label: str = "Cached",
) -> tuple[StreamCacheInfo, int]:
    path = Path(cache_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    rows, cols = matrix
    count = 0
    total_payload_bytes = 0

    try:
        with tmp_path.open("wb") as file_obj:
            _write_cache_header(
                file_obj,
                rows=rows,
                cols=cols,
                frame_ms=frame_ms,
                frame_count=0,
            )
            for payload in payloads:
                payload = bytes(payload)
                if len(payload) == 0 or len(payload) > MAX_CACHE_PAYLOAD_LEN:
                    raise ValueError(
                        f"invalid cache payload length {len(payload)} for frame {count}"
                    )
                file_obj.write(CACHE_FRAME_HEADER.pack(len(payload)))
                file_obj.write(payload)
                count += 1
                total_payload_bytes += len(payload)
                if progress_every > 0 and count % progress_every == 0:
                    print(f"{progress_label} {count} frame(s)...", flush=True)

            if count == 0:
                raise RuntimeError("no frames were written to stream cache")

            file_obj.seek(0)
            _write_cache_header(
                file_obj,
                rows=rows,
                cols=cols,
                frame_ms=frame_ms,
                frame_count=count,
            )
        tmp_path.replace(path)
    except Exception:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise

    return (
        StreamCacheInfo(
            path=path,
            rows=rows,
            cols=cols,
            frame_ms=frame_ms,
            frame_count=count,
        ),
        total_payload_bytes,
    )


def encode_video_cache(
    video_path: Path,
    cache_path: Path,
    *,
    matrix: tuple[int, int],
    fps: int,
    palette_size: int,
    limit: int | None,
    seed: int,
    dither: bool = True,
    saturate: float = 1.0,
    progress_every: int = 240,
) -> tuple[StreamCacheInfo, int]:
    if not 1 <= palette_size <= 256:
        raise ValueError("palette must be between 1 and 256 for indexed-RLE")

    frame_ms = frame_ms_for_fps(fps)

    def payload_iter() -> Iterator[bytes]:
        for result in iter_video_pixel_results(
            video_path,
            matrix=matrix,
            fps=fps,
            palette_size=palette_size,
            limit=limit,
            seed=seed,
            dither=dither,
            saturate=saturate,
        ):
            yield _indexed_rle_payload(result)

    return write_stream_cache_payloads(
        cache_path,
        matrix=matrix,
        frame_ms=frame_ms,
        payloads=payload_iter(),
        progress_every=progress_every,
        progress_label="Encoded",
    )


def send_frames(
    port: str,
    frames,
    *,
    brightness: int,
    loop: bool = False,
    once: bool = False,
    realtime: bool = True,
    progress_every: int = 0,
) -> None:
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be between 0 and 100")

    packets = [
        _packet(CMD_FRAME, brightness, frames.frame_ms, frame.tobytes(order="C"))
        for frame in frames.frames
    ]

    with RawSerial(port) as serial:
        first_pass = True
        sent = 0
        while first_pass or loop:
            first_pass = False
            for packet in packets:
                serial.write_all(packet)
                sent += 1
                if progress_every > 0 and sent % progress_every == 0:
                    print(f"Sent {sent} frame packets...", flush=True)
                if realtime and frames.frame_ms > 0:
                    time.sleep(frames.frame_ms / 1000.0)
            if once:
                break


def send_indexed_rle_video(
    port: str,
    video_path: Path,
    *,
    matrix: tuple[int, int],
    fps: int,
    palette_size: int,
    limit: int | None,
    seed: int,
    dither: bool = True,
    saturate: float = 1.0,
    brightness: int,
    loop: bool = False,
    realtime: bool = True,
    prefill_frames: int = 24,
    progress_every: int = 240,
) -> tuple[int, int]:
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be between 0 and 100")
    if not 1 <= palette_size <= 256:
        raise ValueError("palette must be between 1 and 256 for indexed-RLE")

    frame_ms = frame_ms_for_fps(fps)
    sent = 0

    with RawSerial(port) as serial:
        first_pass = True
        while first_pass or loop:
            first_pass = False
            pass_sent = 0
            delay_s = frame_ms / 1000.0
            next_deadline = time.monotonic()
            for result in iter_video_pixel_results(
                video_path,
                matrix=matrix,
                fps=fps,
                palette_size=palette_size,
                limit=limit,
                seed=seed,
                dither=dither,
                saturate=saturate,
            ):
                payload = _indexed_rle_payload(result)
                packet = _packet(CMD_INDEXED_RLE_FRAME, brightness, frame_ms, payload)
                serial.write_all(packet)
                sent += 1
                pass_sent += 1
                if progress_every > 0 and sent % progress_every == 0:
                    print(f"Sent {sent} indexed-RLE frame packets...", flush=True)
                if realtime and delay_s > 0:
                    if pass_sent > prefill_frames:
                        next_deadline += delay_s
                        remaining = next_deadline - time.monotonic()
                        if remaining > 0:
                            time.sleep(remaining)
                        else:
                            next_deadline = time.monotonic()
                    else:
                        next_deadline = time.monotonic()

    return sent, frame_ms


def send_indexed_rle_cache(
    port: str,
    cache_path: Path,
    *,
    brightness: int,
    loop: bool = False,
    realtime: bool = True,
    prefill_frames: int = 24,
    progress_every: int = 240,
    stop_requested: Callable[[], bool] | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> StreamCacheInfo:
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be between 0 and 100")
    if prefill_frames < 0:
        raise ValueError("prefill must be >= 0")

    info = read_stream_cache_info(cache_path)

    with RawSerial(port) as serial:
        first_pass = True
        sent = 0
        while (first_pass or loop) and not (
            stop_requested is not None and stop_requested()
        ):
            first_pass = False
            pass_sent = 0
            delay_s = info.frame_ms / 1000.0
            next_deadline = time.monotonic()
            for payload in iter_stream_cache_payloads(cache_path):
                if stop_requested is not None and stop_requested():
                    break
                packet = _packet(
                    CMD_INDEXED_RLE_FRAME,
                    brightness,
                    info.frame_ms,
                    payload,
                )
                serial.write_all(packet)
                sent += 1
                pass_sent += 1
                if progress_callback is not None:
                    progress_callback(sent)
                if progress_every > 0 and sent % progress_every == 0:
                    print(f"Sent {sent} cached frame packets...", flush=True)
                if realtime and delay_s > 0:
                    if pass_sent > prefill_frames:
                        next_deadline += delay_s
                        remaining = next_deadline - time.monotonic()
                        if remaining > 0:
                            time.sleep(remaining)
                        else:
                            next_deadline = time.monotonic()
                    else:
                        next_deadline = time.monotonic()

    return info


def _pad_resync(serial: RawSerial) -> None:
    # 半包残留（Ctrl+C 打断 os.write）会让固件停在"等残缺帧剩余字节"：
    # 短命令包会被当成残缺 payload 吃掉，无法恢复。先发一坨 0x00（大于
    # 最大帧 payload 3072 字节），强制固件补满残缺帧、因校验失败自动重同步，
    # 之后再发命令即可稳定命中，无需等待固件超时。
    serial.write_all(b"\x00" * 4096)


def send_clear(port: str) -> None:
    with RawSerial(port) as serial:
        _pad_resync(serial)
        serial.write_all(_packet(CMD_CLEAR, 0, 0))
        time.sleep(0.05)
        serial.write_all(_packet(CMD_CLEAR, 0, 0))


def send_agent_status(
    port: str,
    status: str | int,
    *,
    brightness: int,
    progress: int | None = None,
    repeat: int = 1,
    quota_5h: int | float | str | None = None,
    quota_week: int | float | str | None = None,
) -> None:
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be between 0 and 100")

    payload = agent_status_payload(
        status,
        progress=progress,
        repeat=repeat,
        quota_5h=quota_5h,
        quota_week=quota_week,
    )
    with RawSerial(port) as serial:
        serial.write_all(_packet(CMD_AGENT_STATUS, brightness, 0, payload))


def send_bootloader(port: str) -> None:
    with RawSerial(port) as serial:
        _pad_resync(serial)
        serial.write_all(_packet(CMD_BOOTSEL, 0, 0))


def _common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", default="auto", help="USB CDC port, or auto")
    parser.add_argument("--brightness", type=int, default=3, help="0-100 percent")
    parser.add_argument("--size", type=_matrix, default=(32, 32), help="ROWSxCOLS")
    parser.add_argument("--palette", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--no-dither",
        action="store_true",
        help="disable Floyd-Steinberg dithering (cleaner colour blocks on small matrices)",
    )
    parser.add_argument(
        "--saturate",
        type=float,
        default=1.0,
        help="colour saturation multiplier, e.g. 1.5 for vivid blocks (default: 1.0)",
    )


def _pixelize_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--size", type=_matrix, default=(32, 32), help="ROWSxCOLS")
    parser.add_argument("--palette", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--no-dither",
        action="store_true",
        help="disable Floyd-Steinberg dithering (cleaner colour blocks on small matrices)",
    )
    parser.add_argument(
        "--saturate",
        type=float,
        default=1.0,
        help="colour saturation multiplier, e.g. 1.5 for vivid blocks (default: 1.0)",
    )


def _resolve_port(args) -> str:
    return _auto_port() if args.port == "auto" else args.port


_CJK_RANGES = (
    ("\u4e00", "\u9fff"),   # CJK Unified Ideographs
    ("\u3000", "\u303f"),   # CJK Symbols and Punctuation
    ("\uff00", "\uffef"),   # Fullwidth Forms
    ("\u3400", "\u4dbf"),   # CJK Extension A
)


def _contains_cjk(text: str) -> bool:
    """Return True if `text` contains any Chinese/Japanese/Korean character."""
    return any(
        start <= ch <= end
        for ch in text
        for start, end in _CJK_RANGES
    )


def _load_text_font(text: str, font_size: int):
    """Load a font able to render `text`.

    CJK text uses Noto Sans CJK (Simplified Chinese); otherwise DejaVu.
    Falls back to Liberation, then PIL's built-in bitmap font.
    """
    def _try(paths, *, index: int = 0):
        for p in paths:
            try:
                return ImageFont.truetype(p, size=font_size, index=index)
            except (OSError, IOError):
                continue
        return None

    if _contains_cjk(text):
        # Noto CJK .ttc: 0=JP 1=KR 2=SC 3=TC 4=HK (prefer Simplified Chinese)
        font = _try(
            [
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
                "/usr/share/fonts/truetype/arphic/uming.ttc",
                "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
            ],
            index=2,
        )
        if font is not None:
            return font

    font = _try(
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    )
    if font is not None:
        return font
    return ImageFont.load_default()


def render_text_image(
    text: str,
    matrix: tuple[int, int] = (32, 32),
    *,
    font_size: int | None = None,
    offset_x: int = 0,
    offset_y: int = 0,
    fg_color: tuple[int, int, int] = (255, 255, 255),
    bg_color: tuple[int, int, int] = (0, 0, 0),
) -> np.ndarray:
    rows, cols = matrix
    img = Image.new("RGB", (cols, rows), bg_color)
    draw = ImageDraw.Draw(img)

    if font_size is None:
        font_size = max(6, min(rows, cols) // 2)

    font = _load_text_font(text, font_size)

    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (cols - tw) // 2 + offset_x
    y = (rows - th) // 2 + offset_y
    draw.text((x, y), text, fill=fg_color, font=font)

    return np.flipud(np.array(img))


def render_text_scroll(
    text: str,
    matrix: tuple[int, int] = (32, 32),
    *,
    font_size: int | None = None,
    fg_color: tuple[int, int, int] = (255, 255, 255),
    bg_color: tuple[int, int, int] = (0, 0, 0),
    step: int = 2,
) -> list[np.ndarray]:
    """Render text on a wide canvas and return sliding-frame slices."""
    rows, cols = matrix

    if font_size is None:
        font_size = max(6, rows // 2)

    font = _load_text_font(text, font_size)

    # Measure text and create wide canvas
    temp = Image.new("RGB", (1, 1))
    tdraw = ImageDraw.Draw(temp)
    bbox = tdraw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    # Canvas: text_width + display_width so text scrolls fully in and out
    canvas_w = tw + cols
    img = Image.new("RGB", (canvas_w, rows), bg_color)
    draw = ImageDraw.Draw(img)
    y = (rows - th) // 2
    draw.text((0, y), text, fill=fg_color, font=font)

    # Slice into frames
    frames: list[np.ndarray] = []
    arr = np.flipud(np.array(img))
    for x in range(0, canvas_w - cols + 1, step):
        frames.append(arr[:, x:x + cols, :])

    # Always include the final frame
    last_x = canvas_w - cols
    if (canvas_w - cols) % step != 0:
        frames.append(arr[:, last_x:last_x + cols, :])

    return frames


def rotate_image_np(
    path: Path,
    angle: int,
    matrix: tuple[int, int] = (32, 32),
) -> np.ndarray:
    """Load an image and rotate it by 90/180/270 degrees before pixelizing.

    Positive angles rotate *clockwise* (like a photo app's "rotate right");
    PIL's native rotate() is counter-clockwise, so we negate the angle.
    """
    with Image.open(path) as im:
        im = im.convert("RGB").rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
        return np.array(im)


def render_image_spin(
    path: Path,
    matrix: tuple[int, int] = (32, 32),
    *,
    steps: int = 36,
    bg_color: tuple[int, int, int] = (0, 0, 0),
    direction: str = "ccw",
) -> list[np.ndarray]:
    """Return `steps` frames of the image rotating through a full 360 degrees.

    `direction` is "ccw" (counter-clockwise, the default) or "cw" (clockwise).
    PIL rotates positive angles counter-clockwise, so a negative sign flips it.
    """
    rows, cols = matrix
    size = min(rows, cols)
    sign = -1.0 if direction == "cw" else 1.0

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (size, size), bg_color)
        canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))

    frames: list[np.ndarray] = []
    for i in range(steps):
        angle = sign * i * 360.0 / steps
        rot = canvas.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False)
        out = Image.new("RGB", (cols, rows), bg_color)
        out.paste(rot, ((cols - size) // 2, (rows - size) // 2))
        frames.append(np.array(out))

    return frames


def main() -> int:
    parser = argparse.ArgumentParser(description="Stream frames to Pixel Flow Zephyr firmware")
    sub = parser.add_subparsers(dest="kind", required=True)

    image = sub.add_parser("image", help="pixelize and send one image")
    image.add_argument("input", type=Path)
    image.add_argument("--hold-ms", type=int, default=1000)
    image.add_argument("--loop", action="store_true", help="keep re-sending the image")
    image.add_argument(
        "--rotate",
        type=int,
        choices=[90, 180, 270],
        help="rotate the image 90/180/270 degrees before display",
    )
    image.add_argument(
        "--spin",
        action="store_true",
        help="play a full 360-degree rotation animation",
    )
    image.add_argument(
        "--spin-direction",
        type=str,
        choices=["cw", "ccw"],
        default="ccw",
        help="spin direction: 'ccw' (counter-clockwise, default) or 'cw' (clockwise)",
    )
    image.add_argument(
        "--spin-steps",
        type=int,
        default=36,
        help="frames per full rotation (default: 36)",
    )
    image.add_argument(
        "--spin-ms",
        type=int,
        default=50,
        help="milliseconds per spin frame (default: 50)",
    )
    _common_args(image)

    text_cmd = sub.add_parser("text", help="render text and send to display")
    text_cmd.add_argument("text", type=str, help="text to display")
    text_cmd.add_argument("--hold-ms", type=int, default=2000)
    text_cmd.add_argument("--loop", action="store_true", help="keep re-sending the text")
    text_cmd.add_argument("--font-size", type=int, help="font pixel size (default: auto)")
    text_cmd.add_argument("--offset-x", type=int, default=0, help="horizontal offset")
    text_cmd.add_argument("--offset-y", type=int, default=0, help="vertical offset")
    text_cmd.add_argument(
        "--color",
        type=str,
        default="255,255,255",
        help="foreground colour R,G,B (default: 255,255,255)",
    )
    text_cmd.add_argument(
        "--scroll",
        action="store_true",
        help="scroll text horizontally across the display",
    )
    text_cmd.add_argument(
        "--scroll-step",
        type=int,
        default=2,
        help="pixels to advance per scroll frame (default: 2)",
    )
    text_cmd.add_argument(
        "--scroll-ms",
        type=int,
        default=50,
        help="milliseconds per scroll frame (default: 50)",
    )
    _common_args(text_cmd)

    video = sub.add_parser("video", help="pixelize and stream one video")
    video.add_argument("input", type=Path)
    video.add_argument("--fps", type=int, default=15)
    video.add_argument("--limit", type=int)
    video.add_argument("--loop", action="store_true", help="loop video frames")
    video.add_argument("--raw-rgb", action="store_true", help="send uncompressed RGB frames")
    video.add_argument(
        "--prefill",
        type=int,
        default=24,
        help="compressed stream frames to send before pacing (default: 24)",
    )
    video.add_argument(
        "--fast-fill",
        action="store_true",
        help="send compressed frames as fast as possible; mainly for stress tests",
    )
    video.add_argument(
        "--realtime",
        action="store_true",
        help="pace writes on the host instead of filling the firmware queue",
    )
    _common_args(video)

    encode_video = sub.add_parser(
        "encode-video",
        help="pixelize a video into a reusable compressed stream cache",
    )
    encode_video.add_argument("input", type=Path)
    encode_video.add_argument("output", type=Path)
    encode_video.add_argument("--fps", type=int, default=24)
    encode_video.add_argument("--limit", type=int)
    encode_video.add_argument("--progress-every", type=int, default=240)
    _pixelize_args(encode_video)

    play_cache = sub.add_parser("play-cache", help="send a pre-encoded stream cache")
    play_cache.add_argument("input", type=Path)
    play_cache.add_argument("--loop", action="store_true", help="loop cached frames")
    play_cache.add_argument(
        "--prefill",
        type=int,
        default=24,
        help="cached frames to send before pacing (default: 24)",
    )
    play_cache.add_argument(
        "--fast-fill",
        action="store_true",
        help="send cached frames as fast as possible; mainly for stress tests",
    )
    play_cache.add_argument("--progress-every", type=int, default=240)
    play_cache.add_argument("--port", default="auto", help="USB CDC port, or auto")
    play_cache.add_argument("--brightness", type=int, default=3, help="0-100 percent")

    clear = sub.add_parser("clear", help="clear uploaded frame and return firmware to fallback")
    clear.add_argument("--port", default="auto", help="USB CDC port, or auto")

    agent_status = sub.add_parser(
        "agent-status",
        help="show a firmware-cached Agent status animation",
    )
    agent_status.add_argument("status", choices=sorted(AGENT_STATUS_IDS))
    agent_status.add_argument("--progress", type=int)
    agent_status.add_argument("--quota-5h")
    agent_status.add_argument("--quota-week")
    agent_status.add_argument("--repeat", type=int, default=1)
    agent_status.add_argument("--port", default="auto", help="USB CDC port, or auto")
    agent_status.add_argument("--brightness", type=int, default=3, help="0-100 percent")

    bootloader = sub.add_parser("bootloader", help="reboot firmware into BOOTSEL mode")
    bootloader.add_argument("--port", default="auto", help="USB CDC port, or auto")

    args = parser.parse_args()

    if args.kind == "encode-video":
        info, payload_bytes = encode_video_cache(
            args.input,
            args.output,
            matrix=args.size,
            fps=args.fps,
            palette_size=args.palette,
            limit=args.limit,
            seed=args.seed,
            dither=not args.no_dither,
            saturate=args.saturate,
            progress_every=args.progress_every,
        )
        avg_payload = payload_bytes / info.frame_count
        print(
            f"Wrote {info.frame_count} indexed-RLE frame(s), "
            f"{info.cols}x{info.rows}, {info.frame_ms} ms/frame, "
            f"{payload_bytes} payload bytes ({avg_payload:.1f}/frame) -> {info.path}"
        )
        return 0

    port = _resolve_port(args)

    if args.kind == "clear":
        send_clear(port)
        print(f"Cleared display via {port}")
        return 0

    if args.kind == "agent-status":
        send_agent_status(
            port,
            args.status,
            brightness=args.brightness,
            progress=args.progress,
            quota_5h=args.quota_5h,
            quota_week=args.quota_week,
            repeat=args.repeat,
        )
        print(f"Sent Agent status {args.status} to {port}")
        return 0

    if args.kind == "bootloader":
        send_bootloader(port)
        print(f"Requested BOOTSEL reboot via {port}")
        return 0

    if args.kind == "play-cache":
        info = send_indexed_rle_cache(
            port,
            args.input,
            brightness=args.brightness,
            loop=args.loop,
            realtime=not args.fast_fill,
            prefill_frames=args.prefill,
            progress_every=args.progress_every,
        )
        print(
            f"Sent {info.frame_count} cached indexed-RLE frame(s), "
            f"{info.cols}x{info.rows}, {info.frame_ms} ms/frame to {port}"
        )
        return 0

    if args.kind == "image":
        if args.spin:
            slices = render_image_spin(
                args.input,
                matrix=args.size,
                steps=args.spin_steps,
                direction=args.spin_direction,
            )
            pixelized = np.stack([
                pixelize(
                    s,
                    palette_size=args.palette,
                    matrix=args.size,
                    seed=args.seed,
                    dither=not args.no_dither,
                    saturate=args.saturate,
                ).pixels
                for s in slices
            ], axis=0)
            frames = FirmwareFrames(pixelized, frame_ms=args.spin_ms)
        elif args.rotate:
            img_arr = rotate_image_np(args.input, args.rotate, matrix=args.size)
            result = pixelize(
                img_arr,
                palette_size=args.palette,
                matrix=args.size,
                seed=args.seed,
                dither=not args.no_dither,
                saturate=args.saturate,
            )
            frames = FirmwareFrames(result.pixels[None, :, :, :], frame_ms=args.hold_ms)
        else:
            frames = image_to_firmware_frames(
                args.input,
                matrix=args.size,
                palette_size=args.palette,
                frame_ms=args.hold_ms,
                seed=args.seed,
                dither=not args.no_dither,
                saturate=args.saturate,
            )
        send_frames(
            port,
            frames,
            brightness=args.brightness,
            loop=args.loop,
            once=not args.loop,
        )
    elif args.kind == "text":
        color = tuple(int(v.strip()) for v in args.color.split(","))
        if args.scroll:
            slices = render_text_scroll(
                args.text,
                matrix=args.size,
                font_size=args.font_size,
                fg_color=color,
                step=args.scroll_step,
            )
            pixelized = np.stack([
                pixelize(
                    s,
                    palette_size=args.palette,
                    matrix=args.size,
                    seed=args.seed,
                    dither=not args.no_dither,
                    saturate=args.saturate,
                ).pixels
                for s in slices
            ], axis=0)
            frames = FirmwareFrames(pixelized, frame_ms=args.scroll_ms)
        else:
            img_arr = render_text_image(
                args.text,
                matrix=args.size,
                font_size=args.font_size,
                offset_x=args.offset_x,
                offset_y=args.offset_y,
                fg_color=color,
            )
            result = pixelize(
                img_arr,
                palette_size=args.palette,
                matrix=args.size,
                seed=args.seed,
                dither=not args.no_dither,
                saturate=args.saturate,
            )
            frames = FirmwareFrames(result.pixels[None, :, :, :], frame_ms=args.hold_ms)
        send_frames(
            port,
            frames,
            brightness=args.brightness,
            loop=args.loop,
            once=not args.loop,
        )
    else:
        if args.raw_rgb:
            frames = video_to_firmware_frames(
                args.input,
                matrix=args.size,
                fps=args.fps,
                palette_size=args.palette,
                limit=args.limit,
                seed=args.seed,
            )
            send_frames(
                port,
                frames,
                brightness=args.brightness,
                loop=args.loop,
                realtime=args.realtime,
                progress_every=240,
            )
        else:
            sent, frame_ms = send_indexed_rle_video(
                port,
                args.input,
                matrix=args.size,
                fps=args.fps,
                palette_size=args.palette,
                limit=args.limit,
                seed=args.seed,
                dither=not args.no_dither,
                saturate=args.saturate,
                brightness=args.brightness,
                loop=args.loop,
                realtime=(args.realtime or not args.fast_fill),
                prefill_frames=args.prefill,
            )
            rows, cols = args.size
            print(
                f"Sent {sent} indexed-RLE frame(s), {cols}x{rows}, "
                f"{frame_ms} ms/frame to {port}"
            )
            return 0

    print(
        f"Sent {frames.frame_count} frame(s), {frames.width}x{frames.height}, "
        f"{frames.frame_ms} ms/frame to {port}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
