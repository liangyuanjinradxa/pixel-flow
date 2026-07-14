#!/usr/bin/env python3
"""Minimal test runner — no pytest needed. Runs same test suite."""

import sys
import traceback
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pixelizer import Pixelizer, pixelize


def random_image(h=480, w=640, seed=123):
    rng = np.random.RandomState(seed)
    return rng.randint(0, 256, (h, w, 3), dtype=np.uint8)


passed = 0
failed = 0

def check(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        print(f"  ✅ {name}")
    except Exception as e:
        failed += 1
        print(f"  ❌ {name}: {e}")

# ── palette extraction ──

def test_kmeans_uniform():
    img = np.full((100, 100, 3), [128, 64, 32], dtype=np.uint8)
    result = pixelize(img, palette_size=4)
    c0 = tuple(result.pixels[0, 0])
    for y in range(result.shape[0]):
        for x in range(result.shape[1]):
            assert tuple(result.pixels[y, x]) == c0, f"({y},{x}) diverges"

def test_palette_size_exact():
    for k in [2, 4, 8, 16]:
        img = random_image()
        result = pixelize(img, palette_size=k)
        assert result.palette_size == k

def test_palette_unique():
    img = random_image(seed=7)
    result = pixelize(img, palette_size=16)
    unique = len(set(tuple(c) for c in result.palette))
    assert unique >= 12, f"Only {unique}/16 unique"

# ── matrix dimensions ──

MATRIX_CASES = [
    (32, 32), (16, 16), (8, 8), (8, 16), (16, 8),
    (1, 1), (1, 64), (64, 1), (13, 7), (22, 101), (100, 30),
]

def _make_matrix_test(mat):
    def _inner():
        img = random_image()
        result = pixelize(img, palette_size=8, matrix=mat)
        h, w = mat
        assert result.shape == (h, w)
        assert result.pixels.shape == (h, w, 3)
        assert result.indices.shape == (h, w)
    return _inner

def test_one_pixel():
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(1, 1))
    assert result.shape == (1, 1)
    assert result.indices[0, 0] in range(4)

# ── colour fidelity ──

def test_output_range():
    img = random_image(seed=42)
    result = pixelize(img, palette_size=16, matrix=(32, 32))
    assert result.pixels.min() >= 0
    assert result.pixels.max() <= 255
    assert result.pixels.dtype == np.uint8

def test_palette_contains_output():
    img = random_image(seed=99)
    result = pixelize(img, palette_size=8, matrix=(16, 16))
    palette_set = {tuple(c) for c in result.palette}
    for y in range(result.shape[0]):
        for x in range(result.shape[1]):
            color = tuple(result.pixels[y, x])
            assert color in palette_set, f"Pixel ({y},{x}) = {color} not in palette"

# ── roundtrip ──

def test_to_pil():
    from PIL import Image
    img = random_image()
    result = pixelize(img, palette_size=8, matrix=(20, 20))
    pil_img = result.to_pil()
    assert pil_img.size == (20, 20)
    assert pil_img.mode == "RGB"

def test_to_hex_matrix():
    img = random_image()
    result = pixelize(img, palette_size=4, matrix=(3, 5))
    hex_mat = result.to_hex_matrix()
    assert len(hex_mat) == 3
    assert len(hex_mat[0]) == 5
    assert all(c.startswith("#") for c in hex_mat[0])
    assert all(len(c) == 7 for c in hex_mat[0])

# ── reproducibility ──

def test_seed_determinism():
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    r2 = Pixelizer(palette_size=8, matrix=(16, 16), seed=42).process(img)
    assert np.array_equal(r1.pixels, r2.pixels)
    assert np.array_equal(r1.palette, r2.palette)
    assert np.array_equal(r1.indices, r2.indices)

def test_seed_divergence():
    img = random_image(seed=1)
    r1 = Pixelizer(palette_size=16, seed=1).process(img)
    r2 = Pixelizer(palette_size=16, seed=999).process(img)
    assert not np.array_equal(r1.palette, r2.palette)

# ── edge cases ──

def test_tiny_image():
    img = np.zeros((10, 10, 3), dtype=np.uint8)
    img[:, :5] = [255, 0, 0]
    img[:, 5:] = [0, 0, 255]
    result = pixelize(img, palette_size=4, matrix=(64, 64))
    assert result.shape == (64, 64)

def test_grayscale_input():
    from PIL import Image
    img_gray = np.random.RandomState(0).randint(0, 256, (200, 200)).astype(np.uint8)
    pil = Image.fromarray(img_gray, mode="L")
    result = pixelize(np.array(pil.convert("RGB")), palette_size=8, matrix=(16, 16))
    assert result.shape == (16, 16)

def test_palette_size_gt_pixels():
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    img[0, 0] = [255, 0, 0]
    img[0, 1] = [0, 255, 0]
    img[0, 2] = [0, 0, 255]
    r = pixelize(img, palette_size=256, matrix=(8, 8))
    assert r.shape == (8, 8)
    assert r.palette.shape == (256, 3)

def test_pixelresult_repr():
    img = random_image()
    r = pixelize(img, matrix=(7, 13))
    s = repr(r)
    assert "PixelResult" in s
    assert "shape=(7, 13)" in s

def test_zephyr_header_export():
    import tempfile
    from pathlib import Path
    from pixelizer.firmware import FirmwareFrames, write_zephyr_header

    frames = np.array(
        [[
            [[1, 2, 3], [4, 5, 6]],
            [[7, 8, 9], [10, 11, 12]],
        ]],
        dtype=np.uint8,
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "generated_frames.h"
        write_zephyr_header(FirmwareFrames(frames, frame_ms=77), path)
        text = path.read_text()

    assert "#define PIXEL_FLOW_MEDIA_WIDTH 2U" in text
    assert "#define PIXEL_FLOW_MEDIA_HEIGHT 2U" in text
    assert "#define PIXEL_FLOW_MEDIA_FRAME_COUNT 1U" in text
    assert "#define PIXEL_FLOW_MEDIA_FRAME_MS 77U" in text
    assert "{ 0x01, 0x02, 0x03 }" in text

def test_zephyr_stream_packet():
    import struct
    from stream_zephyr_media import (
        CMD_BOOTSEL,
        CMD_CLEAR,
        CMD_AGENT_STATUS,
        CMD_FRAME,
        CMD_INDEXED_RLE_FRAME,
        AGENT_PROGRESS_NONE,
        AGENT_QUOTA_NONE,
        INDEXED_RLE_FORMAT_8BIT,
        MAGIC,
        VERSION,
        agent_status_payload,
        _indexed_rle_payload,
        _packet,
    )
    from pixelizer.core import PixelResult

    payload = bytes([1, 2, 3, 4])
    packet = _packet(CMD_FRAME, 3, 67, payload)
    header = packet[:18]
    magic, version, cmd, brightness, reserved, frame_ms, payload_len, checksum = (
        struct.unpack("<4sBBBBHII", header)
    )

    assert magic == MAGIC
    assert version == VERSION
    assert cmd == CMD_FRAME
    assert brightness == 3
    assert reserved == 0
    assert frame_ms == 67
    assert payload_len == len(payload)
    assert checksum == sum(payload)
    assert packet[18:] == payload

    clear = _packet(CMD_CLEAR, 0, 0)
    assert len(clear) == 18
    assert struct.unpack("<4sBBBBHII", clear)[2] == CMD_CLEAR

    bootsel = _packet(CMD_BOOTSEL, 0, 0)
    assert len(bootsel) == 18
    assert struct.unpack("<4sBBBBHII", bootsel)[2] == CMD_BOOTSEL

    palette = np.array([[0, 0, 0], [255, 0, 0]], dtype=np.uint8)
    indices = np.array([[0, 0, 1, 1], [1, 1, 1, 0]], dtype=np.int32)
    pixels = palette[indices]
    rle_payload = _indexed_rle_payload(PixelResult(pixels, palette, indices))
    assert rle_payload[:4] == bytes([1, INDEXED_RLE_FORMAT_8BIT, 0, 0])
    assert rle_payload[4:10] == palette.tobytes()
    assert list(rle_payload[10:]) == [2, 0, 5, 1, 1, 0]

    compressed = _packet(CMD_INDEXED_RLE_FRAME, 3, 42, rle_payload)
    assert struct.unpack("<4sBBBBHII", compressed[:18])[2] == CMD_INDEXED_RLE_FRAME

    status_payload = agent_status_payload("running", progress=42, repeat=9)
    assert status_payload == bytes([2, 42, 3, 0])
    status_packet = _packet(CMD_AGENT_STATUS, 3, 0, status_payload)
    assert struct.unpack("<4sBBBBHII", status_packet[:18])[2] == CMD_AGENT_STATUS
    assert status_packet[18:] == status_payload
    assert agent_status_payload("idle") == bytes([0, AGENT_PROGRESS_NONE, 1, 0])
    quota_payload = agent_status_payload(
        "running",
        progress=42,
        repeat=2,
        quota_5h=12.4,
        quota_week=None,
    )
    assert quota_payload == bytes([2, 42, 2, 0, 12, AGENT_QUOTA_NONE])

def test_zephyr_stream_cache():
    import tempfile
    from stream_zephyr_media import (
        CACHE_FORMAT_INDEXED_RLE,
        decode_indexed_rle_payload,
        iter_stream_cache_rgb_frames,
        iter_stream_cache_payloads,
        read_stream_cache_info,
        write_stream_cache_payloads,
    )

    payloads = [
        bytes([1, 1, 0, 0, 0, 0, 0, 255, 0, 0, 4, 0, 4, 1]),
        bytes([0, 1, 0, 0, 8, 9, 10, 8, 0]),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sample.pfvs"
        info, payload_bytes = write_stream_cache_payloads(
            path,
            matrix=(2, 4),
            frame_ms=42,
            payloads=payloads,
        )
        reread = read_stream_cache_info(path)
        roundtrip = list(iter_stream_cache_payloads(path))
        rgb_roundtrip = list(iter_stream_cache_rgb_frames(path))

    assert info.rows == 2
    assert info.cols == 4
    assert info.frame_ms == 42
    assert info.frame_count == 2
    assert info.cache_format == CACHE_FORMAT_INDEXED_RLE
    assert payload_bytes == sum(len(payload) for payload in payloads)
    assert reread == info
    assert roundtrip == payloads
    first_rgb = decode_indexed_rle_payload(payloads[0], matrix=(2, 4))
    assert first_rgb == bytes(
        [
            0, 0, 0,
            0, 0, 0,
            0, 0, 0,
            0, 0, 0,
            255, 0, 0,
            255, 0, 0,
            255, 0, 0,
            255, 0, 0,
        ]
    )
    assert rgb_roundtrip[0] == first_rgb

def test_gui_helpers():
    from PIL import Image
    from pixel_flow_gui import (
        _detect_media_kind,
        _image_to_rgb_array,
        _parse_matrix_pair,
        _parse_positive_int,
        _sanitize_filename,
    )

    assert _sanitize_filename("../my video(1).mp4") == "my_video_1_.mp4"
    assert _detect_media_kind("frame.png", "") == "image"
    assert _detect_media_kind("logo.svg", "") == "image"
    assert _detect_media_kind("clip.mp4", "") == "video"
    assert _detect_media_kind("upload.bin", "image/png") == "image"
    assert _detect_media_kind("upload.bin", "image/svg+xml") == "image"
    assert _parse_positive_int("999", 3, 0, 100) == 100
    assert _parse_positive_int("bad", 3, 0, 100) == 3
    assert _parse_matrix_pair("32", "64") == (32, 64)
    assert _parse_matrix_pair("-1", "999") == (1, 256)
    transparent = Image.new("RGBA", (2, 1), (255, 255, 255, 0))
    transparent.putpixel((1, 0), (0, 255, 0, 255))
    rgb = _image_to_rgb_array(transparent)
    assert tuple(rgb[0, 0]) == (0, 0, 0)
    assert tuple(rgb[0, 1]) == (0, 255, 0)

def test_agent_event_bridge():
    import tempfile
    from PIL import Image
    from pixel_agent_bridge import (
        AgentEventDispatcher,
        agent_event_from_payload,
        make_agent_event,
        render_agent_event,
        write_agent_preview,
    )
    import pixel_agent_bridge

    event = agent_event_from_payload(
        {
            "status": "success",
            "message": "tests done",
            "progress": 150,
            "quota_5h": 33,
            "quota_week": 66,
            "source": "codex",
        }
    )
    assert event.status == "done"
    assert event.progress == 100
    assert event.quota_5h == 33
    assert event.quota_week == 66
    assert make_agent_event("tool_start").status == "running"
    assert make_agent_event("needs_input").status == "waiting"

    running = make_agent_event(
        "running",
        progress=45,
        quota_5h=25,
        quota_week=50,
        created_at=1.0,
    )
    frames = render_agent_event(running, matrix=(32, 32))
    assert frames.frames.shape == (14, 32, 32, 3)
    assert frames.frames.dtype == np.uint8
    assert frames.frame_ms == 85
    assert frames.frames.max() > 0
    assert frames.frames[:, 27:30, :, 2].max() > 100
    assert frames.frames[:, 30, :, :].max() > 100
    assert frames.frames[:, 31, :, :].max() > 100
    assert frames.frames[:, 30, 16:, :].max() == 0
    assert frames.frames[:, 31, 24:, :].max() == 0

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "agent.gif"
        write_agent_preview(frames, path, scale=2)
        assert path.exists()
        with Image.open(path) as image:
            assert getattr(image, "is_animated", False)
            assert image.size == (64, 64)

    sent = []
    original_send_agent_status = pixel_agent_bridge.send_agent_status
    try:
        def fake_send_agent_status(
            port,
            status,
            *,
            brightness,
            progress=None,
            quota_5h=None,
            quota_week=None,
            repeat=1,
        ):
            sent.append((port, status, brightness, progress, quota_5h, quota_week, repeat))

        pixel_agent_bridge.send_agent_status = fake_send_agent_status
        dispatcher = AgentEventDispatcher(
            device_port="/dev/mock",
            brightness=3,
            dry_run=False,
            preview_dir=Path(tmp),
        )
        result = dispatcher.dispatch(running, repeat=2)
        assert result["transport"] == "agent-status"
        assert sent == [("/dev/mock", "running", 3, 45, 25, 50, 2)]
    finally:
        pixel_agent_bridge.send_agent_status = original_send_agent_status

def test_codex_agent_event_hook():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from codex_agent_event import (
        command_label,
        event_payload,
        run_command_with_events,
        send_event,
    )

    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            received.append(payload)
            body = json.dumps({"ok": True, "event": payload}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/event"
    try:
        payload = event_payload("thinking", message="plan", source="codex-test")
        result = send_event(payload, bridge_url=url, timeout=2.0, strict=True)
        assert result.ok
        assert received[-1]["status"] == "thinking"
        assert command_label(["x" * 120], max_len=12).endswith("…")

        rc = run_command_with_events(
            [sys.executable, "-c", "print('ok')"],
            bridge_url=url,
            timeout=2.0,
            strict_events=True,
            source="codex-test",
            message="unit command",
        )
        assert rc == 0
        assert received[-2]["status"] == "tool_start"
        assert received[-1]["status"] == "tool_end"
        assert received[-1]["progress"] == 100

        rc = run_command_with_events(
            [sys.executable, "-c", "raise SystemExit(7)"],
            bridge_url=url,
            timeout=2.0,
            strict_events=True,
            source="codex-test",
            message="bad command",
        )
        assert rc == 7
        assert received[-2]["status"] == "tool_start"
        assert received[-1]["status"] == "error"
    finally:
        server.shutdown()
        server.server_close()

def test_pixel_agent_monitor_classifier():
    from pixel_agent_monitor import (
        MonitorState,
        classify_record,
        command_from_tool_arguments,
        is_display_rate_limit,
        output_failed,
        percent_from_limit,
        quota_from_account_rate_limits,
        seed_quota_from_history,
    )

    state = MonitorState()
    started = classify_record(
        {"type": "event_msg", "payload": {"type": "task_started"}},
        state,
    )
    assert started.status == "thinking"
    quota = classify_record(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {"used_percent": 12.4, "window_minutes": 300},
                    "secondary": {"used_percent": 56.8, "window_minutes": 10080},
                },
            },
        },
        state,
    )
    assert quota.status == "thinking"
    assert quota.quota_5h == 88
    assert quota.quota_week == 43
    assert percent_from_limit({"used_percent": 101.2}) == 0
    assert percent_from_limit({"usedPercent": 6}) == 94
    assert is_display_rate_limit({"limit_id": "codex"})
    assert is_display_rate_limit({"limitId": "codex"})
    assert is_display_rate_limit({})
    assert not is_display_rate_limit({"limit_id": "codex_bengalfox"})
    account_quota = quota_from_account_rate_limits(
        {
            "rateLimitsByLimitId": {
                "codex": {
                    "limitId": "codex",
                    "primary": {"usedPercent": 6},
                    "secondary": {"usedPercent": 1},
                },
                "codex_bengalfox": {
                    "limitId": "codex_bengalfox",
                    "primary": {"usedPercent": 0},
                    "secondary": {"usedPercent": 0},
                },
            }
        }
    )
    assert account_quota == (94, 99)

    internal_quota = classify_record(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "limit_id": "codex_bengalfox",
                    "limit_name": "GPT-5.3-Codex-Spark",
                    "primary": {"used_percent": 0.0, "window_minutes": 300},
                    "secondary": {"used_percent": 0.0, "window_minutes": 10080},
                },
            },
        },
        state,
    )
    assert internal_quota is None
    assert state.quota_5h == 88
    assert state.quota_week == 43
    ignored_session_quota = classify_record(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "limit_id": "codex",
                    "primary": {"used_percent": 72.0, "window_minutes": 300},
                    "secondary": {"used_percent": 19.0, "window_minutes": 10080},
                },
            },
        },
        state,
        use_session_quota=False,
    )
    assert ignored_session_quota is None
    assert state.quota_5h == 88
    assert state.quota_week == 43

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        history = Path(tmp) / "session.jsonl"
        history.write_text(
            "\n".join(
                [
                    '{"type":"event_msg","payload":{"type":"token_count","rate_limits":{"limit_id":"codex","primary":{"used_percent":72.0,"window_minutes":300},"secondary":{"used_percent":19.0,"window_minutes":10080}}}}',
                    '{"type":"event_msg","payload":{"type":"token_count","rate_limits":{"limit_id":"codex_bengalfox","limit_name":"GPT-5.3-Codex-Spark","primary":{"used_percent":0.0,"window_minutes":300},"secondary":{"used_percent":0.0,"window_minutes":10080}}}}',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        seeded_state = MonitorState()
        assert seed_quota_from_history(history, seeded_state)
        assert seeded_state.quota_5h == 28
        assert seeded_state.quota_week == 81

    call = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call-1",
                "arguments": '{"cmd":"python3 tests/run.py"}',
            },
        },
        state,
    )
    assert call.status == "running"
    assert "python3 tests/run.py" in call.message
    assert call.quota_5h == 88
    assert call.quota_week == 43

    ok = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call-1",
                "output": "Process exited with code 0\n",
            },
        },
        state,
    )
    assert ok.status == "thinking"

    failed = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call-2",
                "output": "Exit code: 7\n",
            },
        },
        state,
    )
    assert failed.status == "error"
    assert output_failed("Process exited with code 2")
    assert not output_failed("Process exited with code 0")

    ignored = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call-status",
                "arguments": '{"cmd":"python3 codex_agent_event.py notify running"}',
            },
        },
        state,
    )
    assert ignored is None

    ignored_tool = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "write_stdin",
                "call_id": "call-stdin",
            },
        },
        state,
    )
    assert ignored_tool is None
    ignored_tool_output = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call-stdin",
                "output": "ok",
            },
        },
        state,
    )
    assert ignored_tool_output is None

    unknown_success = classify_record(
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "missing-call",
                "output": "Process exited with code 0",
            },
        },
        state,
    )
    assert unknown_success is None

    final = classify_record(
        {
            "type": "event_msg",
            "payload": {"type": "agent_message", "phase": "final_answer"},
        },
        state,
    )
    assert final.status == "done"
    assert final.progress == 100

    assert command_from_tool_arguments('{"argv":["python3","tests/run.py"]}') == (
        "python3 tests/run.py"
    )

def test_pixel_agent_monitor_done_idle_timer():
    import tempfile
    import pixel_agent_monitor
    from pixel_agent_monitor import PixelEvent, SessionMonitor

    sent = []
    original_post_event = pixel_agent_monitor.post_event

    def fake_post_event(event, bridge_url, timeout, strict):
        sent.append((event, bridge_url, timeout, strict))
        return True

    try:
        pixel_agent_monitor.post_event = fake_post_event
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "session.jsonl"
            session_file.write_text("", encoding="utf-8")
            monitor = SessionMonitor(
                session_root=Path(tmp),
                session_file=session_file,
                bridge_url="http://127.0.0.1:8787/event",
                timeout=1.0,
                poll_interval=0.01,
                min_send_interval=0.0,
                strict=True,
                replay=False,
                quota_source="off",
                app_server_url="ws://127.0.0.1:8791",
                quota_refresh_interval=30.0,
                idle_after_done=0.0,
            )
            monitor.state.quota_5h = 88
            monitor.state.quota_week = 43
            monitor.send_if_needed(PixelEvent("done", "answer ready", 100, 88, 43))
            assert monitor.idle_due_at is not None
            assert monitor.send_idle_if_due()
            assert [entry[0].status for entry in sent] == ["done", "idle"]
            assert sent[-1][0].quota_5h == 88
            assert sent[-1][0].quota_week == 43
            assert monitor.idle_due_at is None

        sent.clear()
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "session.jsonl"
            session_file.write_text("", encoding="utf-8")
            monitor = SessionMonitor(
                session_root=Path(tmp),
                session_file=session_file,
                bridge_url="http://127.0.0.1:8787/event",
                timeout=1.0,
                poll_interval=0.01,
                min_send_interval=0.0,
                strict=True,
                replay=False,
                quota_source="off",
                app_server_url="ws://127.0.0.1:8791",
                quota_refresh_interval=30.0,
                idle_after_done=60.0,
            )
            monitor.send_if_needed(PixelEvent("done", "answer ready", 100))
            assert monitor.idle_due_at is not None
            monitor.send_if_needed(PixelEvent("thinking", "new work"))
            assert monitor.idle_due_at is None
            assert [entry[0].status for entry in sent] == ["done", "thinking"]
    finally:
        pixel_agent_monitor.post_event = original_post_event

# ──────────────────────────────────────────────

print("=" * 60)
print("Pixelizer Unit Tests")
print("=" * 60)
print()

# Register all tests
tests = [
    ("kmeans_uniform", test_kmeans_uniform),
    ("palette_size_exact", test_palette_size_exact),
    ("palette_unique", test_palette_unique),
]

for mat in MATRIX_CASES:
    name = f"matrix_shape_{mat[0]}x{mat[1]}"
    tests.append((name, _make_matrix_test(mat)))

tests += [
    ("one_pixel", test_one_pixel),
    ("output_range", test_output_range),
    ("palette_contains_output", test_palette_contains_output),
    ("to_pil", test_to_pil),
    ("to_hex_matrix", test_to_hex_matrix),
    ("seed_determinism", test_seed_determinism),
    ("seed_divergence", test_seed_divergence),
    ("tiny_image", test_tiny_image),
    ("grayscale_input", test_grayscale_input),
    ("palette_size_gt_pixels", test_palette_size_gt_pixels),
    ("pixelresult_repr", test_pixelresult_repr),
    ("zephyr_header_export", test_zephyr_header_export),
    ("zephyr_stream_packet", test_zephyr_stream_packet),
    ("zephyr_stream_cache", test_zephyr_stream_cache),
    ("gui_helpers", test_gui_helpers),
    ("agent_event_bridge", test_agent_event_bridge),
    ("codex_agent_event_hook", test_codex_agent_event_hook),
    ("pixel_agent_monitor_classifier", test_pixel_agent_monitor_classifier),
    ("pixel_agent_monitor_done_idle_timer", test_pixel_agent_monitor_done_idle_timer),
]

for name, fn in tests:
    check(name, fn)

print()
print(f"Results: {passed}/{passed+failed} passed", end="")
if failed:
    print(f", {failed} FAILED ❌")
else:
    print("  🎉")
print()
sys.exit(0 if failed == 0 else 1)
