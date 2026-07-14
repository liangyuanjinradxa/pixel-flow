#!/usr/bin/env python3
"""Bridge local Agent events to a Pixel Flow USB CDC matrix."""

from __future__ import annotations

import argparse
import json
import math
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageDraw

from pixelizer.firmware import FirmwareFrames
from stream_zephyr_media import _auto_port, send_agent_status


DEFAULT_MATRIX = (22, 101)
DEFAULT_BRIGHTNESS = 3
DEFAULT_HTTP_PORT = 8787

STATUS_ALIASES = {
    "analysis": "thinking",
    "blocked": "waiting",
    "busy": "running",
    "command": "running",
    "command_start": "running",
    "complete": "done",
    "completed": "done",
    "fail": "error",
    "failed": "error",
    "failure": "error",
    "input": "waiting",
    "needs_input": "waiting",
    "passed": "done",
    "plan": "thinking",
    "resumed": "running",
    "started": "running",
    "success": "done",
    "test": "running",
    "tests": "running",
    "tool": "running",
    "tool_done": "done",
    "tool_end": "done",
    "tool_start": "running",
    "wait": "waiting",
    "work": "running",
    "working": "running",
}
AGENT_STATUSES = {"idle", "thinking", "running", "done", "error", "waiting"}


@dataclass(frozen=True)
class AgentEvent:
    status: str
    message: str = ""
    progress: int | None = None
    quota_5h: int | None = None
    quota_week: int | None = None
    source: str = "codex"
    event_id: str = ""
    created_at: float = 0.0

    def public(self) -> dict[str, Any]:
        return asdict(self)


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


def normalize_status(status: str) -> str:
    value = status.strip().lower().replace("-", "_")
    value = STATUS_ALIASES.get(value, value)
    if value not in AGENT_STATUSES:
        allowed = ", ".join(sorted(AGENT_STATUSES))
        raise ValueError(f"unsupported agent status {status!r}; expected one of {allowed}")
    return value


def make_agent_event(
    status: str,
    *,
    message: str = "",
    progress: int | float | str | None = None,
    quota_5h: int | float | str | None = None,
    quota_week: int | float | str | None = None,
    source: str = "codex",
    event_id: str | None = None,
    created_at: float | None = None,
) -> AgentEvent:
    def normalized_percent(value: int | float | str | None) -> int | None:
        if value is None or value == "":
            return None
        return min(max(int(round(float(value))), 0), 100)

    return AgentEvent(
        status=normalize_status(status),
        message=str(message)[:96],
        progress=normalized_percent(progress),
        quota_5h=normalized_percent(quota_5h),
        quota_week=normalized_percent(quota_week),
        source=(str(source).strip() or "codex")[:40],
        event_id=event_id or uuid.uuid4().hex[:12],
        created_at=created_at if created_at is not None else time.time(),
    )


def agent_event_from_payload(payload: dict[str, Any]) -> AgentEvent:
    return make_agent_event(
        str(payload.get("status", payload.get("event", "idle"))),
        message=str(payload.get("message", "")),
        progress=payload.get("progress"),
        quota_5h=payload.get("quota_5h", payload.get("quota5h")),
        quota_week=payload.get("quota_week", payload.get("quotaWeek")),
        source=str(payload.get("source", "codex")),
        event_id=payload.get("event_id"),
    )


def _scale_point(x: float, y: float, rows: int, cols: int) -> tuple[int, int]:
    sx = int(round(x * (cols - 1) / 31.0))
    sy = int(round(y * (rows - 1) / 31.0))
    return sx, sy


def _scale_width(value: int, rows: int, cols: int) -> int:
    return max(1, int(round(value * min(rows, cols) / 32.0)))


def _new_draw(rows: int, cols: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (cols, rows), (0, 0, 0))
    return image, ImageDraw.Draw(image)


def _line(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    *,
    rows: int,
    cols: int,
    fill: tuple[int, int, int],
    width: int = 1,
) -> None:
    scaled = [_scale_point(x, y, rows, cols) for x, y in points]
    draw.line(scaled, fill=fill, width=_scale_width(width, rows, cols), joint="curve")


def _rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    *,
    rows: int,
    cols: int,
    outline: tuple[int, int, int] | None = None,
    fill: tuple[int, int, int] | None = None,
    width: int = 1,
) -> None:
    x0, y0 = _scale_point(box[0], box[1], rows, cols)
    x1, y1 = _scale_point(box[2], box[3], rows, cols)
    draw.rectangle(
        (x0, y0, x1, y1),
        outline=outline,
        fill=fill,
        width=_scale_width(width, rows, cols),
    )


def _ellipse(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    *,
    rows: int,
    cols: int,
    outline: tuple[int, int, int] | None = None,
    fill: tuple[int, int, int] | None = None,
    width: int = 1,
) -> None:
    x0, y0 = _scale_point(box[0], box[1], rows, cols)
    x1, y1 = _scale_point(box[2], box[3], rows, cols)
    draw.ellipse(
        (x0, y0, x1, y1),
        outline=outline,
        fill=fill,
        width=_scale_width(width, rows, cols),
    )


def _array(image: Image.Image) -> np.ndarray:
    return np.asarray(image, dtype=np.uint8)


def _breath(frame_index: int, frame_count: int, low: int, high: int) -> int:
    wave = (math.sin((frame_index / frame_count) * math.tau) + 1.0) / 2.0
    return int(round(low + wave * (high - low)))


def _draw_progress(
    draw: ImageDraw.ImageDraw,
    *,
    rows: int,
    cols: int,
    progress: int | None,
    color: tuple[int, int, int],
    phase: int = 0,
) -> None:
    if progress is None:
        start = 2 + (phase % 20)
        _rect(draw, (2, 27, 29, 29), rows=rows, cols=cols, outline=(8, 18, 28))
        _rect(draw, (start, 27, min(start + 7, 29), 29), rows=rows, cols=cols, fill=color)
        return

    width = int(round(27 * progress / 100.0))
    _rect(draw, (2, 27, 29, 29), rows=rows, cols=cols, outline=(8, 18, 28))
    if width > 0:
        _rect(draw, (2, 27, 2 + width, 29), rows=rows, cols=cols, fill=color)


def _draw_quota_bar(
    draw: ImageDraw.ImageDraw,
    *,
    rows: int,
    cols: int,
    row: float,
    percent: int | None,
    color: tuple[int, int, int],
) -> None:
    if percent is None:
        return

    if percent <= 10:
        fill = (255, 18, 0)
    elif percent <= 25:
        fill = (255, 135, 0)
    else:
        fill = color

    if percent > 0:
        width = int(round(31 * percent / 100.0))
        _rect(draw, (0, row, width, row), rows=rows, cols=cols, fill=fill)


def _draw_quota_bars(
    draw: ImageDraw.ImageDraw,
    *,
    rows: int,
    cols: int,
    quota_5h: int | None,
    quota_week: int | None,
) -> None:
    _draw_quota_bar(
        draw,
        rows=rows,
        cols=cols,
        row=30,
        percent=quota_5h,
        color=(0, 150, 255),
    )
    _draw_quota_bar(
        draw,
        rows=rows,
        cols=cols,
        row=31,
        percent=quota_week,
        color=(80, 235, 40),
    )


def _render_idle(rows: int, cols: int) -> FirmwareFrames:
    frames = []
    for i in range(12):
        glow = _breath(i, 12, 12, 80)
        image, draw = _new_draw(rows, cols)
        _rect(draw, (3, 3, 28, 28), rows=rows, cols=cols, outline=(0, glow, 46), width=1)
        _ellipse(draw, (11, 11, 20, 20), rows=rows, cols=cols, outline=(0, glow, 80), width=1)
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=120, name="agent_idle")


def _render_thinking(rows: int, cols: int) -> FirmwareFrames:
    frames = []
    for i in range(16):
        image, draw = _new_draw(rows, cols)
        _ellipse(draw, (4, 4, 27, 27), rows=rows, cols=cols, outline=(4, 34, 46), width=1)
        for dot in range(8):
            age = (dot - i) % 8
            intensity = max(30, 220 - age * 26)
            angle = (dot / 8.0) * math.tau
            x = 15.5 + math.cos(angle) * 10.5
            y = 15.5 + math.sin(angle) * 10.5
            color = (0, min(255, intensity), min(255, intensity + 25))
            _ellipse(draw, (x - 1.3, y - 1.3, x + 1.3, y + 1.3), rows=rows, cols=cols, fill=color)
        _line(draw, [(11, 15.5), (20, 15.5)], rows=rows, cols=cols, fill=(0, 90, 130), width=1)
        _line(draw, [(15.5, 11), (15.5, 20)], rows=rows, cols=cols, fill=(0, 90, 130), width=1)
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=80, name="agent_thinking")


def _render_running(rows: int, cols: int, progress: int | None) -> FirmwareFrames:
    frames = []
    for i in range(14):
        image, draw = _new_draw(rows, cols)
        sweep = 3 + (i * 2) % 24
        _rect(draw, (2, 2, 29, 25), rows=rows, cols=cols, outline=(0, 40, 95), width=1)
        _line(draw, [(sweep, 4), (sweep + 5, 24)], rows=rows, cols=cols, fill=(0, 90, 180), width=2)
        _line(draw, [(4, 22), (10, 15), (15, 19), (22, 9), (27, 13)], rows=rows, cols=cols, fill=(0, 125, 255), width=2)
        _draw_progress(
            draw,
            rows=rows,
            cols=cols,
            progress=progress,
            color=(0, 135, 255),
            phase=i * 2,
        )
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=85, name="agent_running")


def _render_done(rows: int, cols: int) -> FirmwareFrames:
    frames = []
    for i in range(12):
        glow = _breath(i, 12, 65, 230)
        image, draw = _new_draw(rows, cols)
        _rect(draw, (3, 3, 28, 28), rows=rows, cols=cols, outline=(0, glow, 30), width=1)
        _line(draw, [(7, 16), (13, 22), (25, 9)], rows=rows, cols=cols, fill=(0, glow, 28), width=3)
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=75, name="agent_done")


def _render_error(rows: int, cols: int) -> FirmwareFrames:
    frames = []
    for i in range(10):
        red = 255 if i % 2 == 0 else 80
        image, draw = _new_draw(rows, cols)
        _rect(draw, (3, 3, 28, 28), rows=rows, cols=cols, outline=(red, 0, 0), width=1)
        _line(draw, [(8, 8), (24, 24)], rows=rows, cols=cols, fill=(red, 0, 0), width=3)
        _line(draw, [(24, 8), (8, 24)], rows=rows, cols=cols, fill=(red, 0, 0), width=3)
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=95, name="agent_error")


def _render_waiting(rows: int, cols: int) -> FirmwareFrames:
    frames = []
    for i in range(12):
        amber = _breath(i, 12, 60, 235)
        image, draw = _new_draw(rows, cols)
        _rect(draw, (3, 3, 28, 28), rows=rows, cols=cols, outline=(amber, 120, 0), width=1)
        _line(draw, [(11, 10), (14, 7), (19, 7), (22, 10), (22, 14), (16, 18), (16, 21)], rows=rows, cols=cols, fill=(amber, 150, 0), width=2)
        _ellipse(draw, (14.5, 24, 17.5, 27), rows=rows, cols=cols, fill=(amber, 150, 0))
        frames.append(_array(image))
    return FirmwareFrames(np.stack(frames), frame_ms=110, name="agent_waiting")


def render_agent_event(
    event: AgentEvent,
    *,
    matrix: tuple[int, int] = DEFAULT_MATRIX,
) -> FirmwareFrames:
    rows, cols = matrix
    if rows <= 0 or cols <= 0:
        raise ValueError("matrix dimensions must be positive")

    if event.status == "idle":
        frames = _render_idle(rows, cols)
    elif event.status == "thinking":
        frames = _render_thinking(rows, cols)
    elif event.status == "running":
        frames = _render_running(rows, cols, event.progress)
    elif event.status == "done":
        frames = _render_done(rows, cols)
    elif event.status == "error":
        frames = _render_error(rows, cols)
    elif event.status == "waiting":
        frames = _render_waiting(rows, cols)
    else:
        raise ValueError(f"unsupported agent status {event.status!r}")

    if event.quota_5h is None and event.quota_week is None:
        return frames

    rendered = []
    for frame in frames.frames:
        image = Image.fromarray(frame, mode="RGB")
        draw = ImageDraw.Draw(image)
        _draw_quota_bars(
            draw,
            rows=rows,
            cols=cols,
            quota_5h=event.quota_5h,
            quota_week=event.quota_week,
        )
        rendered.append(_array(image))
    return FirmwareFrames(np.stack(rendered), frame_ms=frames.frame_ms, name=frames.name)


def _scaled_frame(frame: np.ndarray, scale: int, grid: bool = True) -> Image.Image:
    image = Image.fromarray(frame, mode="RGB").resize(
        (frame.shape[1] * scale, frame.shape[0] * scale),
        Image.Resampling.NEAREST,
    )
    if grid:
        draw = ImageDraw.Draw(image)
        grid_color = (45, 49, 54)
        for x in range(0, image.width, scale):
            draw.line((x, 0, x, image.height), fill=grid_color)
        for y in range(0, image.height, scale):
            draw.line((0, y, image.width, y), fill=grid_color)
    return image


def write_agent_preview(
    frames: FirmwareFrames,
    output_path: str | Path,
    *,
    scale: int = 12,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    images = [_scaled_frame(frame, scale) for frame in frames.frames]
    if path.suffix.lower() == ".gif" and len(images) > 1:
        images[0].save(
            path,
            save_all=True,
            append_images=images[1:],
            duration=max(frames.frame_ms, 20),
            loop=0,
        )
    else:
        images[0].save(path)
    return path


def repeat_frames(frames: FirmwareFrames, repeat: int) -> FirmwareFrames:
    if repeat <= 1:
        return frames
    return FirmwareFrames(
        np.concatenate([frames.frames] * repeat, axis=0),
        frame_ms=frames.frame_ms,
        name=frames.name,
    )


class AgentEventDispatcher:
    def __init__(
        self,
        *,
        device_port: str = "auto",
        brightness: int = DEFAULT_BRIGHTNESS,
        matrix: tuple[int, int] = DEFAULT_MATRIX,
        dry_run: bool = False,
        preview_dir: Path | None = None,
    ):
        self.device_port = device_port
        self.brightness = brightness
        self.matrix = matrix
        self.dry_run = dry_run
        self.preview_dir = preview_dir
        self.lock = threading.RLock()
        self.dispatch_lock = threading.Lock()
        self.last_event: AgentEvent | None = None
        self.last_result: dict[str, Any] | None = None
        self.last_error: str | None = None

    def public(self) -> dict[str, Any]:
        with self.lock:
            return {
                "device_port": self.device_port,
                "brightness": self.brightness,
                "matrix": f"{self.matrix[0]}x{self.matrix[1]}",
                "dry_run": self.dry_run,
                "last_event": self.last_event.public() if self.last_event else None,
                "last_result": self.last_result,
                "last_error": self.last_error,
            }

    def dispatch(
        self,
        event: AgentEvent,
        *,
        repeat: int = 1,
        dry_run: bool | None = None,
        brightness: int | None = None,
        preview_out: Path | None = None,
    ) -> dict[str, Any]:
        with self.dispatch_lock:
            run_dry = self.dry_run if dry_run is None else dry_run
            resolved_brightness = self.brightness if brightness is None else brightness
            if not 0 <= resolved_brightness <= 100:
                raise ValueError("brightness must be between 0 and 100")

            frames = repeat_frames(render_agent_event(event, matrix=self.matrix), repeat)
            preview_path: Path | None = preview_out
            if preview_path is None and self.preview_dir is not None:
                preview_path = self.preview_dir / f"{event.event_id}_{event.status}.gif"
            if preview_path is not None:
                write_agent_preview(frames, preview_path)

            port: str | None = None
            transport = "preview"
            if not run_dry:
                port = _auto_port() if self.device_port == "auto" else self.device_port
                send_agent_status(
                    port,
                    event.status,
                    brightness=resolved_brightness,
                    progress=event.progress,
                    quota_5h=event.quota_5h,
                    quota_week=event.quota_week,
                    repeat=repeat,
                )
                transport = "agent-status"

            result = {
                "ok": True,
                "event": event.public(),
                "transport": transport,
                "dry_run": run_dry,
                "port": port,
                "brightness": resolved_brightness,
                "matrix": f"{self.matrix[0]}x{self.matrix[1]}",
                "frame_count": frames.frame_count,
                "frame_ms": frames.frame_ms,
                "preview_path": str(preview_path) if preview_path else None,
            }
            with self.lock:
                self.last_event = event
                self.last_result = result
                self.last_error = None
            return result

    def record_error(self, error: BaseException) -> None:
        with self.lock:
            self.last_error = str(error) or error.__class__.__name__


class AgentEventHandler(BaseHTTPRequestHandler):
    dispatcher: AgentEventDispatcher

    server_version = "PixelAgentBridge/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/health", "/state"):
            self._send_json({"ok": True, "bridge": self.dispatcher.public()})
            return
        self._send_json({"ok": False, "error": "not found"}, status=404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path not in ("/event", "/api/event"):
                self._send_json({"ok": False, "error": "not found"}, status=404)
                return
            payload = self._read_json()
            event = agent_event_from_payload(payload)
            repeat = max(1, min(int(payload.get("repeat", 1)), 20))
            brightness = payload.get("brightness")
            resolved_brightness = int(brightness) if brightness is not None else None
            dry_run = payload.get("dry_run")
            result = self.dispatcher.dispatch(
                event,
                repeat=repeat,
                dry_run=bool(dry_run) if dry_run is not None else None,
                brightness=resolved_brightness,
            )
            self._send_json(result)
        except Exception as exc:
            self.dispatcher.record_error(exc)
            self._send_json({"ok": False, "error": str(exc)}, status=500)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run_server(
    *,
    host: str,
    http_port: int,
    device_port: str,
    brightness: int,
    matrix: tuple[int, int],
    dry_run: bool,
    preview_dir: Path | None,
) -> None:
    dispatcher = AgentEventDispatcher(
        device_port=device_port,
        brightness=brightness,
        matrix=matrix,
        dry_run=dry_run,
        preview_dir=preview_dir,
    )
    AgentEventHandler.dispatcher = dispatcher
    server = ThreadingHTTPServer((host, http_port), AgentEventHandler)
    mode = "dry-run" if dry_run else f"device={device_port}"
    print(f"Pixel Agent Bridge: http://{host}:{http_port} ({mode})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _add_event_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("status", choices=sorted(AGENT_STATUSES | set(STATUS_ALIASES)))
    parser.add_argument("--message", default="")
    parser.add_argument("--progress")
    parser.add_argument("--source", default="codex")
    parser.add_argument("--device-port", default="auto")
    parser.add_argument("--brightness", type=int, default=DEFAULT_BRIGHTNESS)
    parser.add_argument("--size", type=_matrix, default=DEFAULT_MATRIX, help="ROWSxCOLS")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preview-out", type=Path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bridge Agent events to Pixel Flow")
    sub = parser.add_subparsers(dest="command", required=True)

    event_parser = sub.add_parser("event", help="send one Agent event")
    _add_event_args(event_parser)

    serve_parser = sub.add_parser("serve", help="run a local Agent event HTTP bridge")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--http-port", type=int, default=DEFAULT_HTTP_PORT)
    serve_parser.add_argument("--device-port", default="auto")
    serve_parser.add_argument("--brightness", type=int, default=DEFAULT_BRIGHTNESS)
    serve_parser.add_argument("--size", type=_matrix, default=DEFAULT_MATRIX, help="ROWSxCOLS")
    serve_parser.add_argument("--dry-run", action="store_true")
    serve_parser.add_argument("--preview-dir", type=Path)

    args = parser.parse_args()
    if args.command == "serve":
        run_server(
            host=args.host,
            http_port=args.http_port,
            device_port=args.device_port,
            brightness=args.brightness,
            matrix=args.size,
            dry_run=args.dry_run,
            preview_dir=args.preview_dir,
        )
        return 0

    event = make_agent_event(
        args.status,
        message=args.message,
        progress=args.progress,
        source=args.source,
    )
    dispatcher = AgentEventDispatcher(
        device_port=args.device_port,
        brightness=args.brightness,
        matrix=args.size,
        dry_run=args.dry_run,
    )
    result = dispatcher.dispatch(
        event,
        repeat=max(1, args.repeat),
        preview_out=args.preview_out,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
