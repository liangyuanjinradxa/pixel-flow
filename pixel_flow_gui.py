#!/usr/bin/env python3
"""Local browser GUI for Pixel Flow media upload and matrix playback."""

from __future__ import annotations

import argparse
import glob
from io import BytesIO
import json
import mimetypes
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image, ImageDraw

from pixelizer.core import load_image, pixelize
from pixelizer.firmware import FirmwareFrames, frame_ms_for_fps, iter_video_pixel_results
from stream_zephyr_media import (
    _auto_port,
    _indexed_rle_payload,
    iter_stream_cache_rgb_frames,
    read_stream_cache_info,
    send_clear,
    send_frames,
    send_indexed_rle_cache,
    write_stream_cache_payloads,
)


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".svg"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
DEFAULT_ROOT = Path("gui_media")
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
SVG_RASTER_SIZE = 1024
DEFAULT_MATRIX_ROWS = 22
DEFAULT_MATRIX_COLS = 101


def _sanitize_filename(filename: str) -> str:
    cleaned = Path(filename).name.strip().replace(" ", "_")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned)
    return cleaned or "upload.bin"


def _detect_media_kind(filename: str, content_type: str = "") -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in VIDEO_EXTS:
        return "video"
    if content_type.startswith("image/"):
        return "image"
    if content_type.startswith("video/"):
        return "video"
    raise ValueError("unsupported media type")


def _parse_positive_int(value: Any, default: int, lower: int, upper: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(parsed, lower), upper)


def _parse_matrix_pair(rows: Any, cols: Any) -> tuple[int, int]:
    return (
        _parse_positive_int(rows, DEFAULT_MATRIX_ROWS, 1, 256),
        _parse_positive_int(cols, DEFAULT_MATRIX_COLS, 1, 256),
    )


def _list_ports() -> list[str]:
    ports: list[str] = []
    for pattern in ("/dev/cu.usbmodem*", "/dev/ttyACM*", "/dev/tty.usbmodem*"):
        ports.extend(sorted(glob.glob(pattern)))
    return ports


def _public_error(exc: BaseException) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__


def _image_to_rgb_array(image: Image.Image) -> np.ndarray:
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
        background.alpha_composite(rgba)
        image = background.convert("RGB")
    else:
        image = image.convert("RGB")
    return np.array(image, dtype=np.uint8)


def _load_png_bytes(data: bytes) -> np.ndarray:
    with Image.open(BytesIO(data)) as image:
        return _image_to_rgb_array(image)


def _load_svg_with_cairosvg(path: Path) -> np.ndarray:
    try:
        import cairosvg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("cairosvg is not installed") from exc

    png_data = cairosvg.svg2png(
        url=str(path),
        output_width=SVG_RASTER_SIZE,
        output_height=SVG_RASTER_SIZE,
    )
    return _load_png_bytes(png_data)


def _load_svg_with_rsvg(path: Path) -> np.ndarray:
    converter = shutil.which("rsvg-convert")
    if not converter:
        raise RuntimeError("rsvg-convert is not installed")

    result = subprocess.run(
        [
            converter,
            "-w",
            str(SVG_RASTER_SIZE),
            "-h",
            str(SVG_RASTER_SIZE),
            "-f",
            "png",
            str(path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
    )
    return _load_png_bytes(result.stdout)


def _load_svg_with_sips(path: Path) -> np.ndarray:
    converter = shutil.which("sips")
    if not converter:
        raise RuntimeError("sips is not installed")

    with tempfile.TemporaryDirectory(prefix="pixel-flow-svg-") as tmp:
        output_path = Path(tmp) / "rendered.png"
        subprocess.run(
            [
                converter,
                "-s",
                "format",
                "png",
                str(path),
                "--out",
                str(output_path),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
        )
        with Image.open(output_path) as image:
            return _image_to_rgb_array(image)


def _load_svg_with_qlmanage(path: Path) -> np.ndarray:
    converter = shutil.which("qlmanage")
    if not converter:
        raise RuntimeError("qlmanage is not installed")

    with tempfile.TemporaryDirectory(prefix="pixel-flow-svg-") as tmp:
        output_dir = Path(tmp)
        subprocess.run(
            [
                converter,
                "-t",
                "-s",
                str(SVG_RASTER_SIZE),
                "-o",
                str(output_dir),
                str(path),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
        )
        candidates = sorted(
            output_dir.glob("*.png"),
            key=lambda item: (item.stat().st_mtime, item.stat().st_size),
            reverse=True,
        )
        if not candidates:
            raise RuntimeError("qlmanage did not create a PNG thumbnail")
        with Image.open(candidates[0]) as image:
            return _image_to_rgb_array(image)


def _load_upload_image(path: str | Path) -> np.ndarray:
    source = Path(path)
    if source.suffix.lower() != ".svg":
        return load_image(str(source))

    errors: list[str] = []
    for loader in (
        _load_svg_with_cairosvg,
        _load_svg_with_rsvg,
        _load_svg_with_sips,
        _load_svg_with_qlmanage,
    ):
        try:
            return loader(source)
        except Exception as exc:
            errors.append(f"{loader.__name__}: {_public_error(exc)}")

    detail = "; ".join(errors)
    raise RuntimeError(f"无法栅格化 SVG 图片；请安装 cairosvg 或 rsvg-convert。{detail}")


@dataclass
class MediaRecord:
    id: str
    kind: str
    name: str
    original_path: str
    status: str
    message: str
    created_at: float
    rows: int
    cols: int
    palette: int
    fps: int | None = None
    frame_ms: int | None = None
    frame_count: int | None = None
    payload_bytes: int | None = None
    preview_path: str | None = None
    pixel_path: str | None = None
    cache_path: str | None = None
    error: str | None = None

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("original_path", None)
        data.pop("preview_path", None)
        data.pop("pixel_path", None)
        data.pop("cache_path", None)
        data["preview_url"] = (
            f"/preview/{self.id}.png?v={int(self.created_at)}"
            if self.preview_path
            else None
        )
        return data


class MediaLibrary:
    def __init__(self, root: Path):
        self.root = root
        self.uploads = root / "uploads"
        self.previews = root / "previews"
        self.pixels = root / "pixels"
        self.caches = root / "caches"
        self.db_path = root / "library.json"
        self.lock = threading.RLock()
        self.records: dict[str, MediaRecord] = {}
        for path in (self.uploads, self.previews, self.pixels, self.caches):
            path.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.db_path.exists():
            return
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            with self.lock:
                self.records = {
                    item["id"]: MediaRecord(**item)
                    for item in data.get("items", [])
                    if "id" in item
                }
        except Exception:
            self.records = {}

    def _save_locked(self) -> None:
        payload = {
            "items": [
                asdict(item)
                for item in sorted(
                    self.records.values(), key=lambda record: record.created_at
                )
            ]
        }
        tmp_path = self.db_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(self.db_path)

    def add_upload(
        self,
        *,
        filename: str,
        content_type: str,
        data: bytes,
        rows: int,
        cols: int,
        palette: int,
        fps: int,
    ) -> MediaRecord:
        media_id = uuid.uuid4().hex[:12]
        safe_name = _sanitize_filename(filename)
        kind = _detect_media_kind(safe_name, content_type)
        upload_path = self.uploads / f"{media_id}_{safe_name}"
        upload_path.write_bytes(data)
        record = MediaRecord(
            id=media_id,
            kind=kind,
            name=safe_name,
            original_path=str(upload_path),
            status="processing",
            message="排队处理",
            created_at=time.time(),
            rows=rows,
            cols=cols,
            palette=palette,
            fps=fps if kind == "video" else None,
        )
        with self.lock:
            self.records[media_id] = record
            self._save_locked()
        return record

    def list_public(self) -> list[dict[str, Any]]:
        with self.lock:
            return [
                item.public()
                for item in sorted(
                    self.records.values(),
                    key=lambda record: record.created_at,
                    reverse=True,
                )
            ]

    def get(self, media_id: str) -> MediaRecord:
        with self.lock:
            if media_id not in self.records:
                raise KeyError(media_id)
            return self.records[media_id]

    def update(self, media_id: str, **fields: Any) -> None:
        with self.lock:
            record = self.records[media_id]
            for key, value in fields.items():
                setattr(record, key, value)
            self._save_locked()

    def preview_path(self, media_id: str) -> Path:
        record = self.get(media_id)
        if not record.preview_path:
            raise FileNotFoundError(media_id)
        return Path(record.preview_path)


class PlaybackController:
    def __init__(self, library: MediaLibrary):
        self.library = library
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.active_id: str | None = None
        self.status = "idle"
        self.message = "空闲"
        self.sent_frames = 0
        self.port: str | None = None
        self.started_at: float | None = None

    def public(self) -> dict[str, Any]:
        with self.lock:
            running = self.thread is not None and self.thread.is_alive()
            return {
                "running": running,
                "active_id": self.active_id,
                "status": self.status,
                "message": self.message,
                "sent_frames": self.sent_frames,
                "port": self.port,
                "started_at": self.started_at,
            }

    def _set(self, **fields: Any) -> None:
        with self.lock:
            for key, value in fields.items():
                setattr(self, key, value)

    def stop(self) -> None:
        thread: threading.Thread | None
        with self.lock:
            self.stop_event.set()
            thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        with self.lock:
            if self.thread is not None and not self.thread.is_alive():
                self.thread = None
            if self.status == "playing":
                self.status = "stopped"
                self.message = "已停止"

    def play(
        self,
        media_id: str,
        *,
        port: str,
        brightness: int,
        loop: bool,
        prefill: int,
    ) -> None:
        record = self.library.get(media_id)
        if record.status != "ready":
            raise RuntimeError("media is not ready")

        self.stop()
        self.stop_event = threading.Event()
        self._set(
            active_id=media_id,
            status="playing",
            message="准备播放",
            sent_frames=0,
            port=port,
            started_at=time.time(),
        )

        thread = threading.Thread(
            target=self._play_worker,
            args=(record, port, brightness, loop, prefill, self.stop_event),
            daemon=True,
        )
        with self.lock:
            self.thread = thread
        thread.start()

    def clear(self, port: str) -> None:
        self.stop()
        send_clear(port)
        self._set(
            active_id=None,
            status="idle",
            message="已清屏",
            sent_frames=0,
            port=port,
            started_at=None,
        )

    def _play_worker(
        self,
        record: MediaRecord,
        port: str,
        brightness: int,
        loop: bool,
        prefill: int,
        stop_event: threading.Event,
    ) -> None:
        try:
            if record.kind == "image":
                self._set(message="发送图片")
                pixel_path = Path(record.pixel_path or "")
                pixels = np.array(Image.open(pixel_path).convert("RGB"), dtype=np.uint8)
                frames = FirmwareFrames(pixels[None, :, :, :], frame_ms=1000)
                send_frames(
                    port,
                    frames,
                    brightness=brightness,
                    loop=False,
                    once=True,
                    realtime=False,
                )
                self._set(status="idle", message="图片已显示", sent_frames=1)
                return

            cache_path = Path(record.cache_path or "")

            def progress(sent: int) -> None:
                self._set(sent_frames=sent, message=f"播放中 {sent}/{record.frame_count}")

            send_indexed_rle_cache(
                port,
                cache_path,
                brightness=brightness,
                loop=loop,
                realtime=True,
                prefill_frames=prefill,
                progress_every=0,
                stop_requested=stop_event.is_set,
                progress_callback=progress,
            )
            if stop_event.is_set():
                self._set(status="stopped", message="已停止")
            else:
                self._set(status="idle", message="视频播放完成")
        except Exception as exc:
            self._set(status="error", message=_public_error(exc))


def _save_previews(result, *, pixel_path: Path, preview_path: Path) -> None:
    pixel_path.parent.mkdir(parents=True, exist_ok=True)
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_pil().save(pixel_path)
    result.to_pil_grid(scale=12, grid_color=(54, 62, 72)).save(preview_path)


def _render_rgb_preview_jpeg(
    rgb_frame: bytes,
    *,
    rows: int,
    cols: int,
    scale: int = 12,
) -> bytes:
    image = Image.frombytes("RGB", (cols, rows), rgb_frame)
    image = image.resize((cols * scale, rows * scale), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(image)
    grid_color = (54, 62, 72)
    for x in range(0, image.width, scale):
        draw.line((x, 0, x, image.height), fill=grid_color)
    for y in range(0, image.height, scale):
        draw.line((0, y, image.width, y), fill=grid_color)
    output = BytesIO()
    image.save(output, format="JPEG", quality=88)
    return output.getvalue()


def process_record(library: MediaLibrary, media_id: str) -> None:
    record = library.get(media_id)
    matrix = (record.rows, record.cols)
    pixel_path = library.pixels / f"{record.id}.png"
    preview_path = library.previews / f"{record.id}.png"
    try:
        library.update(media_id, status="processing", error=None)
        if record.kind == "image":
            library.update(media_id, message="生成图片像素预览")
            image = _load_upload_image(record.original_path)
            result = pixelize(
                image,
                palette_size=record.palette,
                matrix=matrix,
                seed=42,
            )
            _save_previews(result, pixel_path=pixel_path, preview_path=preview_path)
            library.update(
                media_id,
                status="ready",
                message="可播放",
                pixel_path=str(pixel_path),
                preview_path=str(preview_path),
                frame_ms=1000,
                frame_count=1,
                error=None,
            )
            return

        library.update(media_id, message="压缩视频帧")
        cache_path = library.caches / f"{record.id}.pfvs"
        frame_ms = frame_ms_for_fps(record.fps or 24)
        seen_first = False
        processed = 0

        def payloads():
            nonlocal seen_first, processed
            for result in iter_video_pixel_results(
                record.original_path,
                matrix=matrix,
                fps=record.fps or 24,
                palette_size=record.palette,
                seed=42,
            ):
                if not seen_first:
                    _save_previews(
                        result,
                        pixel_path=pixel_path,
                        preview_path=preview_path,
                    )
                    library.update(
                        media_id,
                        preview_path=str(preview_path),
                        pixel_path=str(pixel_path),
                    )
                    seen_first = True
                processed += 1
                if processed % 120 == 0:
                    library.update(media_id, message=f"已压缩 {processed} 帧")
                yield _indexed_rle_payload(result)

        info, payload_bytes = write_stream_cache_payloads(
            cache_path,
            matrix=matrix,
            frame_ms=frame_ms,
            payloads=payloads(),
            progress_every=0,
        )
        library.update(
            media_id,
            status="ready",
            message="可播放",
            cache_path=str(cache_path),
            frame_ms=info.frame_ms,
            frame_count=info.frame_count,
            payload_bytes=payload_bytes,
            preview_path=str(preview_path),
            pixel_path=str(pixel_path),
            error=None,
        )
    except Exception as exc:
        library.update(
            media_id,
            status="error",
            message=_public_error(exc),
            error=traceback.format_exc(),
        )


def _parse_multipart(headers, body: bytes) -> tuple[dict[str, str], dict[str, Any]]:
    content_type = headers.get("Content-Type", "")
    raw = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
        + body
    )
    message = BytesParser(policy=policy.default).parsebytes(raw)
    fields: dict[str, str] = {}
    files: dict[str, Any] = {}
    if not message.is_multipart():
        return fields, files
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename:
            files[name] = {
                "filename": filename,
                "content_type": part.get_content_type(),
                "data": payload,
            }
        else:
            fields[name] = payload.decode(errors="replace")
    return fields, files


INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Pixel Flow 控制台</title>
  <style>
    :root {
      --bg: #f5f6f1;
      --panel: #ffffff;
      --ink: #17201d;
      --muted: #63706b;
      --line: #d9ded7;
      --accent: #5aa80f;
      --accent-ink: #ffffff;
      --blue: #245c8a;
      --danger: #b42318;
      --shadow: 0 12px 28px rgba(20, 32, 28, 0.08);
    }

    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      letter-spacing: 0;
    }
    button, input, select { font: inherit; letter-spacing: 0; }
    button {
      min-height: 44px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      color: var(--ink);
      padding: 0 14px;
      cursor: pointer;
    }
    button:hover { border-color: #aeb8b1; }
    button:focus-visible, input:focus-visible, select:focus-visible {
      outline: 3px solid rgba(90, 168, 15, 0.28);
      outline-offset: 2px;
    }
    button.primary {
      background: var(--accent);
      color: var(--accent-ink);
      border-color: var(--accent);
      font-weight: 700;
    }
    button.secondary {
      color: var(--blue);
      border-color: #b7c9d8;
    }
    button.danger {
      color: var(--danger);
      border-color: #e4b5b0;
    }
    button:disabled {
      opacity: 0.48;
      cursor: not-allowed;
    }
    .app-header {
      background: #eef1ea;
      border-bottom: 1px solid var(--line);
      padding: 16px clamp(16px, 3vw, 32px);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 20px;
      flex-wrap: wrap;
    }
    h1 {
      margin: 0;
      font-size: 24px;
      line-height: 1.2;
    }
    .status-strip {
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
    }
    .status-pill {
      min-height: 36px;
      display: inline-flex;
      align-items: center;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      padding: 0 10px;
      color: var(--muted);
      font-size: 14px;
      font-variant-numeric: tabular-nums;
    }
    main {
      width: min(1440px, 100%);
      margin: 0 auto;
      padding: clamp(16px, 3vw, 32px);
      display: grid;
      grid-template-columns: minmax(320px, 420px) 1fr;
      gap: 24px;
      align-items: start;
    }
    section {
      min-width: 0;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
    }
    .upload-panel {
      padding: 18px;
      display: grid;
      gap: 16px;
    }
    .panel-title {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 12px;
    }
    h2 {
      margin: 0;
      font-size: 18px;
      line-height: 1.25;
    }
    .drop-zone {
      min-height: 176px;
      border: 2px dashed #bac5bd;
      border-radius: 8px;
      background: #fbfcf8;
      display: grid;
      place-items: center;
      padding: 18px;
      text-align: center;
      cursor: pointer;
    }
    .drop-zone strong {
      display: block;
      font-size: 17px;
      margin-bottom: 6px;
    }
    .drop-zone span {
      color: var(--muted);
      font-size: 14px;
      overflow-wrap: anywhere;
    }
    .drop-zone.dragging {
      border-color: var(--accent);
      background: #f1f8e9;
    }
    .drop-zone input {
      position: absolute;
      inline-size: 1px;
      block-size: 1px;
      opacity: 0;
      pointer-events: none;
    }
    .settings-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
    }
    label {
      display: grid;
      gap: 6px;
      font-size: 13px;
      color: var(--muted);
      font-weight: 650;
    }
    input, select {
      width: 100%;
      min-height: 44px;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 0 10px;
      background: #fff;
      color: var(--ink);
    }
    input[type="range"] {
      padding: 0;
    }
    .form-actions {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
    }
    .library-panel {
      padding: 18px;
      min-height: 420px;
    }
    .toolbar {
      display: grid;
      grid-template-columns: minmax(180px, 1fr) 120px 92px 110px 96px;
      gap: 10px;
      align-items: end;
      margin-bottom: 16px;
    }
    .media-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(188px, 1fr));
      gap: 14px;
    }
    .media-card {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      overflow: hidden;
      display: grid;
      grid-template-rows: auto 1fr auto;
      min-height: 294px;
    }
    .thumb {
      aspect-ratio: 1 / 1;
      background: #111;
      display: grid;
      place-items: center;
      overflow: hidden;
    }
    .thumb img {
      width: 100%;
      height: 100%;
      object-fit: contain;
      image-rendering: pixelated;
    }
    .thumb .placeholder {
      color: #d9ded7;
      font-size: 13px;
      padding: 12px;
      text-align: center;
    }
    .media-body {
      padding: 12px;
      display: grid;
      gap: 6px;
    }
    .media-name {
      font-weight: 700;
      overflow-wrap: anywhere;
      line-height: 1.25;
    }
    .meta {
      color: var(--muted);
      font-size: 13px;
      font-variant-numeric: tabular-nums;
    }
    .badge {
      justify-self: start;
      min-height: 26px;
      border-radius: 8px;
      padding: 3px 8px;
      border: 1px solid var(--line);
      color: var(--muted);
      background: #f8faf6;
      font-size: 12px;
      font-weight: 700;
    }
    .badge.ready {
      border-color: #b8d7a5;
      color: #2d6811;
      background: #f0f8eb;
    }
    .badge.error {
      border-color: #e4b5b0;
      color: var(--danger);
      background: #fff5f4;
    }
    .media-actions {
      padding: 12px;
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 8px;
      border-top: 1px solid var(--line);
    }
    .empty {
      min-height: 260px;
      border: 1px dashed var(--line);
      border-radius: 8px;
      display: grid;
      place-items: center;
      color: var(--muted);
    }
    .toast {
      position: fixed;
      inset-inline-end: 18px;
      inset-block-end: 18px;
      max-width: min(420px, calc(100vw - 36px));
      background: #17201d;
      color: #fff;
      border-radius: 8px;
      padding: 12px 14px;
      box-shadow: var(--shadow);
      display: none;
      z-index: 20;
    }
    .toast.show { display: block; }
    .preview-modal {
      position: fixed;
      inset: 0;
      background: rgba(16, 24, 22, 0.58);
      display: grid;
      place-items: center;
      padding: 18px;
      z-index: 15;
    }
    .preview-modal[hidden] {
      display: none;
    }
    .preview-shell {
      width: min(720px, 100%);
      max-height: calc(100dvh - 36px);
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
      display: grid;
      grid-template-rows: auto minmax(0, 1fr) auto;
      overflow: hidden;
    }
    .preview-head,
    .preview-foot {
      padding: 14px 16px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      border-bottom: 1px solid var(--line);
    }
    .preview-foot {
      border-top: 1px solid var(--line);
      border-bottom: 0;
      justify-content: flex-end;
    }
    .preview-title {
      min-width: 0;
      display: grid;
      gap: 2px;
    }
    .preview-title strong,
    .preview-title span {
      overflow-wrap: anywhere;
    }
    .preview-title span {
      color: var(--muted);
      font-size: 13px;
      font-variant-numeric: tabular-nums;
    }
    .preview-stage {
      min-height: 320px;
      background: #111;
      display: grid;
      place-items: center;
      padding: 18px;
    }
    .preview-stage img {
      width: min(100%, 560px);
      height: auto;
      max-height: calc(100dvh - 190px);
      object-fit: contain;
      image-rendering: pixelated;
      background: #111;
    }
    @media (max-width: 960px) {
      main { grid-template-columns: 1fr; }
      .toolbar { grid-template-columns: 1fr 1fr; }
    }
    @media (max-width: 560px) {
      .settings-grid, .toolbar { grid-template-columns: 1fr; }
      .media-grid { grid-template-columns: 1fr; }
      .media-actions { grid-template-columns: 1fr; }
      .preview-stage { min-height: 260px; }
    }
  </style>
</head>
<body>
  <header class="app-header">
    <h1>Pixel Flow 控制台</h1>
    <div class="status-strip" aria-live="polite">
      <span class="status-pill" id="deviceStatus">端口: 检查中</span>
      <span class="status-pill" id="playStatus">播放: 空闲</span>
    </div>
  </header>

  <main>
    <section class="panel upload-panel" aria-labelledby="uploadTitle">
      <div class="panel-title">
        <h2 id="uploadTitle">上传</h2>
      </div>
      <form id="uploadForm">
        <label class="drop-zone" id="dropZone">
          <input id="fileInput" type="file" name="file" accept="image/*,video/*" required>
          <span>
            <strong>选择图片或视频</strong>
            <span id="fileName">未选择文件</span>
          </span>
        </label>
        <div class="settings-grid">
          <label>行数
            <input name="rows" type="number" min="1" max="256" value="22">
          </label>
          <label>列数
            <input name="cols" type="number" min="1" max="256" value="101">
          </label>
          <label>调色板
            <input name="palette" type="number" min="1" max="256" value="16">
          </label>
          <label>视频 FPS
            <input name="fps" type="number" min="1" max="60" value="24">
          </label>
        </div>
        <div class="form-actions">
          <button class="primary" id="uploadButton" type="submit">上传并像素化</button>
          <button type="button" id="refreshButton">刷新</button>
        </div>
      </form>
    </section>

    <section class="panel library-panel" aria-labelledby="libraryTitle">
      <div class="panel-title">
        <h2 id="libraryTitle">媒体库</h2>
      </div>
      <div class="toolbar">
        <label>端口
          <select id="portSelect"></select>
        </label>
        <label>亮度
          <input id="brightnessInput" type="number" min="0" max="100" value="3">
        </label>
        <label>预填帧
          <input id="prefillInput" type="number" min="0" max="240" value="24">
        </label>
        <button class="secondary" id="stopButton" type="button">停止/清屏</button>
        <button id="portsButton" type="button">端口</button>
      </div>
      <div id="mediaGrid" class="media-grid"></div>
    </section>
  </main>

  <div class="toast" id="toast" role="status" aria-live="polite"></div>
  <div class="preview-modal" id="previewModal" hidden>
    <div class="preview-shell" role="dialog" aria-modal="true" aria-labelledby="previewTitle">
      <div class="preview-head">
        <div class="preview-title">
          <strong id="previewTitle">预览</strong>
          <span id="previewMeta"></span>
        </div>
        <button id="previewCloseTop" type="button" aria-label="关闭预览">关闭</button>
      </div>
      <div class="preview-stage">
        <img id="previewImage" alt="像素矩阵预览">
      </div>
      <div class="preview-foot">
        <button class="primary" id="previewClose" type="button">完成</button>
      </div>
    </div>
  </div>

  <script>
    const els = {
      form: document.getElementById('uploadForm'),
      file: document.getElementById('fileInput'),
      fileName: document.getElementById('fileName'),
      drop: document.getElementById('dropZone'),
      grid: document.getElementById('mediaGrid'),
      port: document.getElementById('portSelect'),
      brightness: document.getElementById('brightnessInput'),
      prefill: document.getElementById('prefillInput'),
      deviceStatus: document.getElementById('deviceStatus'),
      playStatus: document.getElementById('playStatus'),
      toast: document.getElementById('toast'),
      uploadButton: document.getElementById('uploadButton'),
      previewModal: document.getElementById('previewModal'),
      previewImage: document.getElementById('previewImage'),
      previewTitle: document.getElementById('previewTitle'),
      previewMeta: document.getElementById('previewMeta')
    };
    const currentItems = new Map();

    function toast(message) {
      els.toast.textContent = message;
      els.toast.classList.add('show');
      setTimeout(() => els.toast.classList.remove('show'), 3600);
    }

    function escapeHtml(value) {
      return String(value ?? '').replace(/[&<>"']/g, char => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
      }[char]));
    }

    async function request(path, options = {}) {
      const response = await fetch(path, options);
      const data = await response.json().catch(() => ({}));
      if (!response.ok || data.ok === false) {
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      return data;
    }

    function statusBadge(item) {
      const text = item.status === 'ready' ? '可播放'
        : item.status === 'error' ? '错误'
        : '处理中';
      return `<span class="badge ${item.status}">${text}</span>`;
    }

    function metaText(item) {
      const size = `${item.cols}x${item.rows}`;
      if (item.kind === 'video') {
        const frames = item.frame_count ? `${item.frame_count} 帧` : item.message;
        return `${size} · ${item.fps || 24}fps · ${frames}`;
      }
      return `${size} · ${item.palette} 色`;
    }

    function render(items) {
      currentItems.clear();
      items.forEach(item => currentItems.set(item.id, item));
      if (!items.length) {
        els.grid.innerHTML = '<div class="empty">暂无媒体</div>';
        return;
      }
      els.grid.innerHTML = items.map(item => `
        <article class="media-card">
          <div class="thumb">
            ${item.preview_url
              ? `<img alt="${escapeHtml(item.name)}" src="${item.preview_url}">`
              : `<span class="placeholder">${escapeHtml(item.message || '处理中')}</span>`}
          </div>
          <div class="media-body">
            ${statusBadge(item)}
            <div class="media-name">${escapeHtml(item.name)}</div>
            <div class="meta">${item.kind === 'video' ? '视频' : '图片'} · ${escapeHtml(metaText(item))}</div>
            <div class="meta">${escapeHtml(item.message || '')}</div>
          </div>
          <div class="media-actions">
            <button data-action="preview" data-id="${item.id}" ${item.status !== 'ready' ? 'disabled' : ''}>预览</button>
            <button class="primary" data-action="play" data-id="${item.id}" ${item.status !== 'ready' ? 'disabled' : ''}>播放</button>
            <button data-action="loop" data-id="${item.id}" ${item.status !== 'ready' || item.kind !== 'video' ? 'disabled' : ''}>循环</button>
          </div>
        </article>
      `).join('');
    }

    function renderPorts(ports) {
      const current = els.port.value || 'auto';
      const options = ['auto', ...ports];
      els.port.innerHTML = options.map(port =>
        `<option value="${port}">${port === 'auto' ? '自动' : port}</option>`
      ).join('');
      if (options.includes(current)) els.port.value = current;
      els.deviceStatus.textContent = ports.length ? `端口: ${ports[0]}` : '端口: 未发现';
    }

    async function refresh() {
      try {
        const data = await request('/api/media');
        renderPorts(data.ports || []);
        render(data.items || []);
        const player = data.player || {};
        const frames = player.sent_frames ? ` · ${player.sent_frames} 帧` : '';
        els.playStatus.textContent = `播放: ${player.message || '空闲'}${frames}`;
      } catch (error) {
        toast(error.message);
      }
    }

    async function play(id, loop) {
      try {
        await request('/api/play', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            id,
            loop,
            port: els.port.value,
            brightness: Number(els.brightness.value),
            prefill: Number(els.prefill.value)
          })
        });
        await refresh();
      } catch (error) {
        toast(error.message);
      }
    }

    function openPreview(id) {
      const item = currentItems.get(id);
      if (!item || item.status !== 'ready') return;
      els.previewTitle.textContent = item.name;
      els.previewMeta.textContent = `${item.kind === 'video' ? '视频' : '图片'} · ${metaText(item)}`;
      els.previewImage.removeAttribute('src');
      els.previewModal.hidden = false;
      if (item.kind === 'video') {
        els.previewImage.src = `/preview-stream/${item.id}.mjpg?t=${Date.now()}`;
      } else {
        els.previewImage.src = item.preview_url;
      }
    }

    function closePreview() {
      els.previewImage.removeAttribute('src');
      els.previewModal.hidden = true;
    }

    els.form.addEventListener('submit', async event => {
      event.preventDefault();
      if (!els.file.files.length) return;
      els.uploadButton.disabled = true;
      const body = new FormData(els.form);
      try {
        await request('/api/upload', { method: 'POST', body });
        els.form.reset();
        els.fileName.textContent = '未选择文件';
        await refresh();
      } catch (error) {
        toast(error.message);
      } finally {
        els.uploadButton.disabled = false;
      }
    });

    els.file.addEventListener('change', () => {
      els.fileName.textContent = els.file.files[0]?.name || '未选择文件';
    });

    els.drop.addEventListener('dragover', event => {
      event.preventDefault();
      els.drop.classList.add('dragging');
    });
    els.drop.addEventListener('dragleave', () => els.drop.classList.remove('dragging'));
    els.drop.addEventListener('drop', event => {
      event.preventDefault();
      els.drop.classList.remove('dragging');
      if (event.dataTransfer.files.length) {
        els.file.files = event.dataTransfer.files;
        els.fileName.textContent = els.file.files[0].name;
      }
    });

    els.grid.addEventListener('click', event => {
      const button = event.target.closest('button[data-action]');
      if (!button) return;
      if (button.dataset.action === 'preview') {
        openPreview(button.dataset.id);
        return;
      }
      play(button.dataset.id, button.dataset.action === 'loop');
    });

    document.getElementById('refreshButton').addEventListener('click', refresh);
    document.getElementById('portsButton').addEventListener('click', refresh);
    document.getElementById('previewClose').addEventListener('click', closePreview);
    document.getElementById('previewCloseTop').addEventListener('click', closePreview);
    els.previewModal.addEventListener('click', event => {
      if (event.target === els.previewModal) closePreview();
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !els.previewModal.hidden) closePreview();
    });
    document.getElementById('stopButton').addEventListener('click', async () => {
      try {
        await request('/api/clear', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ port: els.port.value })
        });
        await refresh();
      } catch (error) {
        toast(error.message);
      }
    });

    refresh();
    setInterval(refresh, 1500);
  </script>
</body>
</html>
"""


class PixelFlowHandler(BaseHTTPRequestHandler):
    library: MediaLibrary
    player: PlaybackController

    server_version = "PixelFlowGUI/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                self._send_html(INDEX_HTML)
                return
            if parsed.path == "/api/media":
                self._send_json(
                    {
                        "ok": True,
                        "items": self.library.list_public(),
                        "ports": _list_ports(),
                        "player": self.player.public(),
                    }
                )
                return
            if parsed.path.startswith("/preview-stream/") and parsed.path.endswith(".mjpg"):
                media_id = Path(parsed.path).stem
                self._send_preview_stream(media_id, parsed.query)
                return
            if parsed.path.startswith("/preview/") and parsed.path.endswith(".png"):
                media_id = Path(parsed.path).stem
                self._send_file(self.library.preview_path(media_id), "image/png")
                return
            self._send_json({"ok": False, "error": "not found"}, status=404)
        except Exception as exc:
            self._send_json({"ok": False, "error": _public_error(exc)}, status=500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/upload":
                self._handle_upload()
                return
            if parsed.path == "/api/play":
                data = self._read_json()
                port = self._resolve_port(str(data.get("port", "auto")))
                brightness = _parse_positive_int(data.get("brightness"), 3, 0, 100)
                prefill = _parse_positive_int(data.get("prefill"), 24, 0, 240)
                self.player.play(
                    str(data.get("id", "")),
                    port=port,
                    brightness=brightness,
                    loop=bool(data.get("loop", False)),
                    prefill=prefill,
                )
                self._send_json({"ok": True, "player": self.player.public()})
                return
            if parsed.path == "/api/clear":
                data = self._read_json()
                port = self._resolve_port(str(data.get("port", "auto")))
                self.player.clear(port)
                self._send_json({"ok": True, "player": self.player.public()})
                return
            self._send_json({"ok": False, "error": "not found"}, status=404)
        except Exception as exc:
            self._send_json({"ok": False, "error": _public_error(exc)}, status=500)

    def _handle_upload(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise RuntimeError("empty upload")
        if length > MAX_UPLOAD_BYTES:
            raise RuntimeError("upload is too large")
        body = self.rfile.read(length)
        fields, files = _parse_multipart(self.headers, body)
        if "file" not in files:
            raise RuntimeError("missing file")
        uploaded = files["file"]
        rows, cols = _parse_matrix_pair(fields.get("rows"), fields.get("cols"))
        palette = _parse_positive_int(fields.get("palette"), 16, 1, 256)
        fps = _parse_positive_int(fields.get("fps"), 24, 1, 60)
        record = self.library.add_upload(
            filename=uploaded["filename"],
            content_type=uploaded["content_type"],
            data=uploaded["data"],
            rows=rows,
            cols=cols,
            palette=palette,
            fps=fps,
        )
        threading.Thread(
            target=process_record,
            args=(self.library, record.id),
            daemon=True,
        ).start()
        self._send_json({"ok": True, "item": record.public()}, status=201)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        data = self.rfile.read(length)
        return json.loads(data.decode("utf-8"))

    def _resolve_port(self, value: str) -> str:
        if value == "auto":
            return _auto_port()
        return value

    def _send_html(self, html: str) -> None:
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str) -> None:
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_preview_stream(self, media_id: str, query: str) -> None:
        record = self.library.get(media_id)
        if record.status != "ready" or record.kind != "video" or not record.cache_path:
            raise RuntimeError("video preview is not ready")

        params = parse_qs(query)
        scale = _parse_positive_int(
            params.get("scale", ["12"])[0],
            default=12,
            lower=4,
            upper=24,
        )
        should_loop = params.get("loop", ["0"])[0] == "1"
        cache_path = Path(record.cache_path)
        info = read_stream_cache_info(cache_path)
        frame_delay = max(info.frame_ms / 1000.0, 0.001)
        boundary = "pixel-flow-frame"

        self.send_response(200)
        self.send_header(
            "Content-Type",
            f"multipart/x-mixed-replace; boundary={boundary}",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            while True:
                for rgb_frame in iter_stream_cache_rgb_frames(cache_path):
                    started = time.monotonic()
                    frame = _render_rgb_preview_jpeg(
                        rgb_frame,
                        rows=info.rows,
                        cols=info.cols,
                        scale=scale,
                    )
                    self.wfile.write(f"--{boundary}\r\n".encode("ascii"))
                    self.wfile.write(b"Content-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii"))
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
                    remaining = frame_delay - (time.monotonic() - started)
                    if remaining > 0:
                        time.sleep(remaining)
                if not should_loop:
                    break
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


def run(host: str, port: int, root: Path) -> None:
    library = MediaLibrary(root)
    player = PlaybackController(library)
    PixelFlowHandler.library = library
    PixelFlowHandler.player = player
    server = ThreadingHTTPServer((host, port), PixelFlowHandler)
    print(f"Pixel Flow GUI: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        player.stop()
        server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local Pixel Flow GUI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    run(args.host, args.port, args.root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
