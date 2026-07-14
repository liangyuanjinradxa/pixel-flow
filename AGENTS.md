# Pixel Flow Agent Events

When working in this repository, keep the 32x32 Pixel Flow matrix synchronized
with the actual Agent phase through the local Agent event bridge.

Use this phase contract:

- Prefer keeping `python3 pixel_agent_monitor.py` running as a sidecar so Codex
  JSONL session events automatically update the panel.
- Send `thinking` before reading or planning non-trivial work.
- Send `running` before making edits, flashing firmware, or performing active
  implementation work.
- Run meaningful shell commands through `codex_agent_event.py run -- ...` so
  the bridge emits `tool_start`, then `tool_end` or `error` based on the exit
  code.
- Send `waiting` immediately before stopping for user input.
- Rely on the global Codex `notify` wrapper for best-effort turn-end status, but
  do not treat it as a substitute for phase updates while the turn is running.

Common commands:

```bash
python3 codex_agent_event.py notify thinking --message "reading files"
python3 codex_agent_event.py notify running --message "editing firmware"
python3 codex_agent_event.py run --message "unit tests" -- python3 tests/run.py
python3 codex_agent_event.py notify waiting --message "waiting for user"
python3 codex_agent_event.py notify done --message "task complete"
```

The default bridge is `http://127.0.0.1:8787/event`. Event delivery is best
effort by default; do not let a missing bridge or unplugged matrix block normal
repo work. Use `--strict-events` only when explicitly validating the event
pipeline itself.

This machine's Codex `notify` command is wrapped by
`/Users/xiangzelong/.codex/pixel_flow_notify.py`, so turn completion already
emits a best-effort `codex.notify` event while preserving the original desktop
notification path.
