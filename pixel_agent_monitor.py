#!/usr/bin/env python3
"""Mirror Codex session activity to the Pixel Flow Agent bridge.

This is a best-effort sidecar. It tails Codex JSONL session files and maps
observable events to the small firmware-cached Agent status protocol exposed by
pixel_agent_bridge.py.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import socket
import struct
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


DEFAULT_BRIDGE_URL = "http://127.0.0.1:8787/event"
DEFAULT_SESSION_ROOT = Path.home() / ".codex" / "sessions"
DEFAULT_APP_SERVER_URL = "ws://127.0.0.1:8791"
DEFAULT_IDLE_AFTER_DONE = 3.0
DISPLAY_RATE_LIMIT_IDS = {"codex"}
IGNORED_RATE_LIMIT_IDS = {"codex_bengalfox"}
CODEX_EVENT_TOOLS = (
    "codex_agent_event.py",
    "pixel_agent_bridge.py event",
    "pixel_agent_monitor.py",
    "127.0.0.1:8787",
)
IGNORED_TOOL_NAMES = {"write_stdin"}
EXIT_CODE_RE = re.compile(r"(?:Process exited with code|Exit code):?\s*(-?\d+)")


@dataclass(frozen=True)
class PixelEvent:
    status: str
    message: str
    progress: int | None = None
    quota_5h: int | None = None
    quota_week: int | None = None


@dataclass(frozen=True)
class ToolCall:
    name: str
    label: str


@dataclass
class MonitorState:
    active_tools: dict[str, ToolCall] = field(default_factory=dict)
    current_status: str = "thinking"
    quota_5h: int | None = None
    quota_week: int | None = None


def shorten(text: str, limit: int = 64) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "..."


def find_latest_session_file(root: Path = DEFAULT_SESSION_ROOT) -> Path:
    files = [path for path in root.rglob("*.jsonl") if path.is_file()]
    if not files:
        raise FileNotFoundError(f"no Codex session jsonl files under {root}")
    return max(files, key=lambda path: path.stat().st_mtime)


def parse_json_maybe(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def command_from_tool_arguments(arguments: Any) -> str:
    parsed = parse_json_maybe(arguments)
    if not isinstance(parsed, dict):
        return ""
    cmd = parsed.get("cmd")
    if isinstance(cmd, str):
        return cmd
    argv = parsed.get("argv")
    if isinstance(argv, list):
        return " ".join(str(item) for item in argv)
    return ""


def is_status_transport_command(command: str) -> bool:
    return any(token in command for token in CODEX_EVENT_TOOLS)


def tool_label(payload: dict[str, Any]) -> str:
    name = str(payload.get("name") or payload.get("type") or "tool")
    if name == "exec_command":
        command = command_from_tool_arguments(payload.get("arguments"))
        if command:
            return f"exec: {shorten(command)}"
    if name == "apply_patch":
        return "apply patch"
    if name == "parallel":
        return "parallel tools"
    return shorten(name)


def output_failed(output: Any) -> bool:
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
    lowered = text.lower()
    for match in EXIT_CODE_RE.finditer(text):
        try:
            if int(match.group(1)) != 0:
                return True
        except ValueError:
            return True
    return (
        "apply_patch verification failed" in lowered
        or "failed to parse" in lowered
        or "traceback (most recent call last)" in lowered
    )


def _dict_get_any(value: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in value:
            return value[key]
    return None


def used_percent_from_limit(value: Any) -> int | None:
    if not isinstance(value, dict):
        return None
    used_percent = _dict_get_any(value, "usedPercent", "used_percent")
    if used_percent is None:
        return None
    return min(max(int(round(float(used_percent))), 0), 100)


def percent_from_limit(value: Any) -> int | None:
    used_percent = used_percent_from_limit(value)
    if used_percent is None:
        return None
    return 100 - used_percent


def is_display_rate_limit(rate_limits: dict[str, Any]) -> bool:
    """Return whether this bucket is the user-visible Codex quota."""
    limit_id = _dict_get_any(rate_limits, "limitId", "limit_id")
    if limit_id in IGNORED_RATE_LIMIT_IDS:
        return False
    if limit_id is None:
        return True
    return str(limit_id) in DISPLAY_RATE_LIMIT_IDS


def quota_from_rate_limit_snapshot(snapshot: dict[str, Any]) -> tuple[int | None, int | None]:
    return (
        percent_from_limit(snapshot.get("primary")),
        percent_from_limit(snapshot.get("secondary")),
    )


def quota_from_account_rate_limits(result: dict[str, Any]) -> tuple[int | None, int | None]:
    by_limit_id = result.get("rateLimitsByLimitId")
    if isinstance(by_limit_id, dict):
        for limit_id in DISPLAY_RATE_LIMIT_IDS:
            snapshot = by_limit_id.get(limit_id)
            if isinstance(snapshot, dict):
                return quota_from_rate_limit_snapshot(snapshot)

    snapshot = result.get("rateLimits")
    if isinstance(snapshot, dict) and is_display_rate_limit(snapshot):
        return quota_from_rate_limit_snapshot(snapshot)

    return None, None


def _socket_read_exact(sock: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("websocket closed while reading")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _websocket_send_text(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    header = bytearray([0x81])
    if len(payload) < 126:
        header.append(0x80 | len(payload))
    elif len(payload) <= 0xFFFF:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", len(payload)))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", len(payload)))

    mask = os.urandom(4)
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    sock.sendall(bytes(header) + mask + masked)


def _websocket_recv_text(sock: socket.socket) -> str:
    while True:
        first, second = _socket_read_exact(sock, 2)
        opcode = first & 0x0F
        masked = (second & 0x80) != 0
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", _socket_read_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _socket_read_exact(sock, 8))[0]

        mask = _socket_read_exact(sock, 4) if masked else b""
        payload = _socket_read_exact(sock, length)
        if masked:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))

        if opcode == 0x1:
            return payload.decode("utf-8")
        if opcode == 0x8:
            raise ConnectionError("websocket closed")
        if opcode == 0x9:
            # Ignore pings for this short-lived client; the next read will complete quickly.
            continue


def _app_server_request(
    app_server_url: str,
    requests: list[dict[str, Any]],
    *,
    timeout: float,
) -> dict[int, dict[str, Any]]:
    parsed = urllib.parse.urlparse(app_server_url)
    if parsed.scheme != "ws":
        raise ValueError("only ws:// app-server URLs are supported")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    key = base64.b64encode(os.urandom(16)).decode("ascii")
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            response += chunk
        if not response.startswith(b"HTTP/1.1 101"):
            raise ConnectionError(response.split(b"\r\n", 1)[0].decode("utf-8", "replace"))

        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode("ascii")
        headers = response.split(b"\r\n\r\n", 1)[0].decode("utf-8", "replace").lower()
        if accept.lower() not in headers:
            raise ConnectionError("websocket accept header mismatch")

        replies: dict[int, dict[str, Any]] = {}
        for request_payload in requests:
            request_id = int(request_payload["id"])
            _websocket_send_text(sock, json.dumps(request_payload, separators=(",", ":")))

            deadline = time.monotonic() + timeout
            while request_id not in replies:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("app-server response timed out")
                sock.settimeout(remaining)
                message = json.loads(_websocket_recv_text(sock))
                if not isinstance(message, dict):
                    continue
                message_id = message.get("id")
                if message_id == request_id:
                    replies[request_id] = message

        return replies


def fetch_app_server_quota(app_server_url: str, timeout: float) -> tuple[int | None, int | None]:
    replies = _app_server_request(
        app_server_url,
        [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": "pixel-flow-quota",
                        "version": "0.1.0",
                    },
                    "capabilities": None,
                },
            },
            {
                "id": 2,
                "method": "account/rateLimits/read",
                "params": None,
            },
        ],
        timeout=timeout,
    )
    response = replies.get(2)
    if not isinstance(response, dict):
        return None, None
    if "error" in response:
        raise RuntimeError(response["error"])
    result = response.get("result")
    if not isinstance(result, dict):
        return None, None
    return quota_from_account_rate_limits(result)


def update_state_quota(
    state: MonitorState,
    quota_5h: int | None,
    quota_week: int | None,
) -> bool:
    changed = False
    if quota_5h is not None and quota_5h != state.quota_5h:
        state.quota_5h = quota_5h
        changed = True
    if quota_week is not None and quota_week != state.quota_week:
        state.quota_week = quota_week
        changed = True
    return changed


def update_quota_from_rate_limits(payload: dict[str, Any], state: MonitorState) -> bool:
    rate_limits = payload.get("rate_limits")
    if not isinstance(rate_limits, dict):
        return False
    if not is_display_rate_limit(rate_limits):
        return False

    quota_5h = percent_from_limit(rate_limits.get("primary"))
    quota_week = percent_from_limit(rate_limits.get("secondary"))
    return update_state_quota(state, quota_5h, quota_week)


def seed_quota_from_history(path: Path, state: MonitorState) -> bool:
    changed = False
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for record in iter_json_lines(handle):
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            if payload.get("type") != "token_count":
                continue
            if update_quota_from_rate_limits(payload, state):
                changed = True
    return changed


def with_quota(
    state: MonitorState,
    status: str,
    message: str,
    progress: int | None = None,
) -> PixelEvent:
    return PixelEvent(
        status,
        message,
        progress,
        quota_5h=state.quota_5h,
        quota_week=state.quota_week,
    )


def classify_record(
    record: dict[str, Any],
    state: MonitorState,
    *,
    use_session_quota: bool = True,
) -> PixelEvent | None:
    record_type = record.get("type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None

    payload_type = payload.get("type")

    if record_type == "event_msg":
        if payload_type == "task_started":
            return with_quota(state, "thinking", "task started")
        if payload_type == "user_message":
            return with_quota(state, "thinking", "new user request")
        if payload_type == "task_complete":
            return with_quota(state, "done", "task complete", 100)
        if payload_type == "token_count":
            if use_session_quota and update_quota_from_rate_limits(payload, state):
                return with_quota(state, state.current_status, "quota updated")
            return None
        if payload_type == "patch_apply_end":
            if payload.get("success") is False:
                return with_quota(state, "error", "patch failed")
            return with_quota(state, "thinking", "patch applied")
        if payload_type == "agent_message":
            phase = payload.get("phase")
            if phase == "final_answer":
                return with_quota(state, "done", "answer ready", 100)
            if phase == "commentary":
                return with_quota(state, "thinking", "agent update")
        return None

    if record_type != "response_item":
        return None

    if payload_type == "reasoning":
        return with_quota(state, "thinking", "reasoning")

    if payload_type in {"function_call", "custom_tool_call"}:
        name = str(payload.get("name") or payload_type)
        call_id = str(payload.get("call_id") or payload.get("id") or "")
        label = tool_label(payload)
        if name in IGNORED_TOOL_NAMES:
            if call_id:
                state.active_tools[call_id] = ToolCall(name, "status transport")
            return None
        if name == "exec_command":
            command = command_from_tool_arguments(payload.get("arguments"))
            if is_status_transport_command(command):
                if call_id:
                    state.active_tools[call_id] = ToolCall(name, "status transport")
                return None
        if call_id:
            state.active_tools[call_id] = ToolCall(name, label)
        return with_quota(state, "running", label)

    if payload_type in {"function_call_output", "custom_tool_call_output"}:
        call_id = str(payload.get("call_id") or "")
        tool = state.active_tools.pop(call_id, None)
        if tool is not None and tool.label == "status transport":
            return None
        output = payload.get("output")
        if tool is None:
            if output_failed(output):
                return with_quota(state, "error", "tool failed")
            return None
        label = tool.label
        if output_failed(output):
            return with_quota(state, "error", f"{label} failed")
        return with_quota(state, "thinking", f"{label} done")

    if payload_type == "message":
        if payload.get("phase") == "final_answer":
            return with_quota(state, "done", "answer ready", 100)

    return None


def post_event(event: PixelEvent, bridge_url: str, timeout: float, strict: bool) -> bool:
    body: dict[str, Any] = {
        "status": event.status,
        "message": event.message,
        "source": "codex.monitor",
    }
    if event.progress is not None:
        body["progress"] = event.progress
    if event.quota_5h is not None:
        body["quota_5h"] = event.quota_5h
    if event.quota_week is not None:
        body["quota_week"] = event.quota_week
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        bridge_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
        return True
    except Exception:
        if strict:
            raise
        return False


def iter_json_lines(lines: Iterable[str]) -> Iterable[dict[str, Any]]:
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            yield record


class SessionMonitor:
    def __init__(
        self,
        *,
        session_root: Path,
        session_file: Path | None,
        bridge_url: str,
        timeout: float,
        poll_interval: float,
        min_send_interval: float,
        strict: bool,
        replay: bool,
        quota_source: str,
        app_server_url: str,
        quota_refresh_interval: float,
        idle_after_done: float,
    ) -> None:
        self.session_root = session_root
        self.session_file = session_file
        self.bridge_url = bridge_url
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.min_send_interval = min_send_interval
        self.strict = strict
        self.replay = replay
        self.quota_source = quota_source
        self.app_server_url = app_server_url
        self.quota_refresh_interval = quota_refresh_interval
        self.idle_after_done = max(idle_after_done, 0.0)
        self.state = MonitorState()
        self.offset = 0
        self.last_sent: PixelEvent | None = None
        self.last_sent_at = 0.0
        self.last_quota_refresh_at = 0.0
        self.idle_due_at: float | None = None

    def select_session(self) -> None:
        latest = self.session_file or find_latest_session_file(self.session_root)
        if self.session_file is None and latest != getattr(self, "current_session", None):
            self.current_session = latest
            self.state = MonitorState()
            self.last_quota_refresh_at = 0.0
            self.idle_due_at = None
            if (
                self.quota_source == "session"
                and not self.replay
                and seed_quota_from_history(latest, self.state)
            ):
                print(
                    f"Seeded quota {self.state.quota_5h}/{self.state.quota_week} from {latest.name}",
                    flush=True,
                )
            self.offset = 0 if self.replay else latest.stat().st_size
            print(f"Watching {latest}", flush=True)
        elif not hasattr(self, "current_session"):
            self.current_session = latest
            if (
                self.quota_source == "session"
                and not self.replay
                and seed_quota_from_history(latest, self.state)
            ):
                print(
                    f"Seeded quota {self.state.quota_5h}/{self.state.quota_week} from {latest.name}",
                    flush=True,
                )
            self.offset = 0 if self.replay else latest.stat().st_size
            print(f"Watching {latest}", flush=True)

    def refresh_quota_if_needed(self, *, force: bool = False) -> PixelEvent | None:
        if self.quota_source != "app-server":
            return None
        now = time.monotonic()
        if (
            not force
            and self.last_quota_refresh_at > 0
            and now - self.last_quota_refresh_at < self.quota_refresh_interval
        ):
            return None
        self.last_quota_refresh_at = now
        try:
            quota_5h, quota_week = fetch_app_server_quota(
                self.app_server_url,
                timeout=self.timeout,
            )
        except Exception as exc:
            if self.strict:
                raise
            print(f"quota refresh failed: {shorten(exc)}", flush=True)
            return None
        if update_state_quota(self.state, quota_5h, quota_week):
            return with_quota(self.state, self.state.current_status, "quota updated")
        return None

    def send_idle_if_due(self) -> bool:
        if self.idle_due_at is None:
            return False
        if time.monotonic() < self.idle_due_at:
            return False
        self.idle_due_at = None
        self.send_if_needed(with_quota(self.state, "idle", "idle"))
        return True

    def poll_once(self) -> int:
        self.select_session()
        quota_event = self.refresh_quota_if_needed()
        if quota_event is not None:
            self.send_if_needed(quota_event)
        path: Path = self.current_session
        size = path.stat().st_size
        if size < self.offset:
            self.offset = 0
        if size == self.offset:
            self.send_idle_if_due()
            return 0

        with path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(self.offset)
            lines = handle.readlines()
            self.offset = handle.tell()

        count = 0
        for record in iter_json_lines(lines):
            event = classify_record(
                record,
                self.state,
                use_session_quota=self.quota_source == "session",
            )
            if event is None:
                continue
            self.send_if_needed(event)
            count += 1
        self.send_idle_if_due()
        return count

    def send_if_needed(self, event: PixelEvent) -> None:
        now = time.monotonic()
        if (
            self.last_sent == event
            and now - self.last_sent_at < self.min_send_interval
        ):
            return
        if (
            self.last_sent is not None
            and self.last_sent.status == event.status
            and self.last_sent.message == event.message
            and now - self.last_sent_at < self.min_send_interval
        ):
            return
        ok = post_event(event, self.bridge_url, self.timeout, self.strict)
        if ok:
            print(f"{event.status}: {event.message}", flush=True)
            self.state.current_status = event.status
            self.last_sent = event
            self.last_sent_at = now
            if event.status == "done":
                self.idle_due_at = now + self.idle_after_done
            elif event.status != "idle":
                self.idle_due_at = None

    def run_forever(self) -> None:
        try:
            while True:
                self.poll_once()
                time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            return


def main() -> int:
    parser = argparse.ArgumentParser(description="Mirror Codex JSONL activity to Pixel Flow")
    parser.add_argument("--session-root", type=Path, default=DEFAULT_SESSION_ROOT)
    parser.add_argument("--session-file", type=Path)
    parser.add_argument("--bridge-url", default=DEFAULT_BRIDGE_URL)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--poll-interval", type=float, default=0.25)
    parser.add_argument("--min-send-interval", type=float, default=0.35)
    parser.add_argument(
        "--quota-source",
        choices=("app-server", "session", "off"),
        default="app-server",
        help="source for 5h/week quota bars; app-server reads account/rateLimits/read",
    )
    parser.add_argument("--app-server-url", default=DEFAULT_APP_SERVER_URL)
    parser.add_argument("--quota-refresh-interval", type=float, default=30.0)
    parser.add_argument("--idle-after-done", type=float, default=DEFAULT_IDLE_AFTER_DONE)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument(
        "--replay",
        action="store_true",
        help="process existing records instead of starting at the current file end",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="poll once and exit; useful for tests and dry checks",
    )
    args = parser.parse_args()

    monitor = SessionMonitor(
        session_root=args.session_root,
        session_file=args.session_file,
        bridge_url=args.bridge_url,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        min_send_interval=args.min_send_interval,
        strict=args.strict,
        replay=args.replay,
        quota_source=args.quota_source,
        app_server_url=args.app_server_url,
        quota_refresh_interval=args.quota_refresh_interval,
        idle_after_done=args.idle_after_done,
    )
    if args.once:
        monitor.poll_once()
    else:
        monitor.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
