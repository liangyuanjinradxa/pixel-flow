#!/usr/bin/env python3
"""Codex-facing helpers for emitting Pixel Flow Agent events."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Sequence


DEFAULT_BRIDGE_URL = "http://127.0.0.1:8787/event"
DEFAULT_TIMEOUT = 10.0


@dataclass(frozen=True)
class EventSendResult:
    ok: bool
    status: str
    error: str | None = None
    response: dict[str, Any] | None = None


def event_payload(
    status: str,
    *,
    message: str = "",
    progress: int | float | str | None = None,
    source: str = "codex",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": status,
        "message": message,
        "source": source,
    }
    if progress is not None:
        payload["progress"] = progress
    if extra:
        payload.update(extra)
    return payload


def send_event(
    payload: dict[str, Any],
    *,
    bridge_url: str = DEFAULT_BRIDGE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    strict: bool = False,
) -> EventSendResult:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        bridge_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            parsed = json.loads(raw) if raw else {}
            ok = bool(parsed.get("ok", response.status < 400))
            if strict and not ok:
                raise RuntimeError(parsed.get("error", "event bridge returned ok=false"))
            return EventSendResult(ok=ok, status=str(payload.get("status", "")), response=parsed)
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        if strict:
            raise RuntimeError(f"failed to send agent event: {message}") from exc
        return EventSendResult(ok=False, status=str(payload.get("status", "")), error=message)


def command_label(command: Sequence[str], max_len: int = 96) -> str:
    text = " ".join(command)
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def run_command_with_events(
    command: Sequence[str],
    *,
    bridge_url: str = DEFAULT_BRIDGE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    strict_events: bool = False,
    source: str = "codex",
    message: str = "",
    cwd: str | None = None,
) -> int:
    if not command:
        raise ValueError("command must not be empty")

    label = message or command_label(command)
    started_at = time.time()
    send_event(
        event_payload("tool_start", message=label, source=source),
        bridge_url=bridge_url,
        timeout=timeout,
        strict=strict_events,
    )

    completed = subprocess.run(command, cwd=cwd)
    elapsed_ms = int(round((time.time() - started_at) * 1000))
    if completed.returncode == 0:
        send_event(
            event_payload(
                "tool_end",
                message=f"{label} ok in {elapsed_ms}ms",
                source=source,
                progress=100,
            ),
            bridge_url=bridge_url,
            timeout=timeout,
            strict=strict_events,
        )
    else:
        send_event(
            event_payload(
                "error",
                message=f"{label} failed with {completed.returncode}",
                source=source,
            ),
            bridge_url=bridge_url,
            timeout=timeout,
            strict=strict_events,
        )
    return int(completed.returncode)


def _bridge_url(value: str | None) -> str:
    return value or os.environ.get("PIXEL_AGENT_BRIDGE_URL", DEFAULT_BRIDGE_URL)


def _timeout(value: float | None) -> float:
    if value is not None:
        return value
    env_value = os.environ.get("PIXEL_AGENT_TIMEOUT")
    if env_value:
        return float(env_value)
    return DEFAULT_TIMEOUT


def _source(value: str | None) -> str:
    return value or os.environ.get("PIXEL_AGENT_SOURCE", "codex")


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bridge-url")
    parser.add_argument("--timeout", type=float)
    parser.add_argument("--source")
    parser.add_argument(
        "--strict-events",
        action="store_true",
        help="fail if the Pixel Agent bridge cannot receive the event",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Emit Pixel Flow events from Codex")
    sub = parser.add_subparsers(dest="command", required=True)

    notify = sub.add_parser("notify", help="send one event")
    notify.add_argument("status")
    notify.add_argument("--message", default="")
    notify.add_argument("--progress")
    _add_common(notify)

    run = sub.add_parser("run", help="run a command with start/end/error events")
    run.add_argument("--message", default="")
    run.add_argument("--cwd")
    _add_common(run)
    run.add_argument("argv", nargs=argparse.REMAINDER)

    args = parser.parse_args()
    bridge_url = _bridge_url(args.bridge_url)
    timeout = _timeout(args.timeout)
    source = _source(args.source)

    if args.command == "notify":
        result = send_event(
            event_payload(
                args.status,
                message=args.message,
                progress=args.progress,
                source=source,
            ),
            bridge_url=bridge_url,
            timeout=timeout,
            strict=args.strict_events,
        )
        print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
        return 0 if result.ok or not args.strict_events else 1

    command = list(args.argv)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("run requires a command after --")
    return run_command_with_events(
        command,
        bridge_url=bridge_url,
        timeout=timeout,
        strict_events=args.strict_events,
        source=source,
        message=args.message,
        cwd=args.cwd,
    )


if __name__ == "__main__":
    raise SystemExit(main())
