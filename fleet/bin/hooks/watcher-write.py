#!/usr/bin/env python3
"""
watcher-write.py — Subagent watcher hook script.

Reads a Claude Code hook event from stdin (JSON) and writes to the
subagent watcher SQLite database. Called by PreToolUse, PostToolUse,
and Stop hooks.

Invocation: stdin receives the hook event JSON.
Env: KARAKOS_WORKSPACE defaults to ~/.karakos/workspace
     WATCHER_AGENT_NAME: override agent name (defaults to env var AMOS_AGENT_NAME or 'unknown')
"""

import json
import os
import sqlite3
import sys
import time
import uuid

from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[2] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
WORKSPACE = os.environ.get("KARAKOS_WORKSPACE") or str(_paths.home())
DB_PATH = os.path.join(WORKSPACE, "data/subagent-watcher.db")
AGENT_NAME = (
    os.environ.get("WATCHER_AGENT_NAME")
    or os.environ.get("AMOS_AGENT_NAME")
    or "unknown"
)

# Max retries on DB lock before dropping the event
MAX_RETRIES = 3
RETRY_DELAYS_MS = [50, 100, 200]

# ── PII allowlists ────────────────────────────────────────────────────────────

# Tools where both input and output previews are safe to log.
SAFE_PREVIEW_TOOLS = {
    "Glob",
    "Grep",
    "LS",
    "TodoWrite",
    "ToolSearch",
    "WebFetch",
    "WebSearch",
}

# Tools where ONLY input is safe (output may be sensitive).
INPUT_ONLY_PREVIEW = {
    "Read",
    "Edit",
    "Write",
}

# Bash: log command only if it starts with a known-safe prefix.
BASH_SAFE_PREFIXES = (
    "ls ",
    "ls\n",
    "cat /etc/",
    "git status",
    "git log",
    "git diff",
    "git branch",
    'sqlite3 ',
    "systemctl status",
    "df ",
    "du ",
    "pwd",
    "date",
    "uptime",
    "which ",
)


def is_bash_safe(command: str) -> bool:
    cmd = command.strip()
    return any(cmd.startswith(p) for p in BASH_SAFE_PREFIXES)


def compute_previews(tool_name: str, tool_input: dict | None, tool_output: dict | str | None):
    """Return (input_preview, output_preview, input_redacted)."""
    if tool_name in SAFE_PREVIEW_TOOLS:
        inp = str(tool_input or "")[:200] if tool_input else None
        out = str(tool_output or "")[:200] if tool_output else None
        return inp, out, 0

    if tool_name in INPUT_ONLY_PREVIEW:
        # file_path or equivalent is safe; content is not
        inp = None
        if tool_input:
            # Prefer file_path / path keys
            for key in ("file_path", "path", "pattern", "query"):
                if key in tool_input:
                    inp = str(tool_input[key])[:200]
                    break
        return inp, None, 1

    if tool_name == "Bash":
        command = (tool_input or {}).get("command", "")
        if is_bash_safe(command):
            return command[:200], None, 0
        return None, None, 1

    # Everything else: name only, preview suppressed
    return None, None, 1


def open_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def with_retry(fn):
    """Call fn(), retrying on OperationalError (lock) up to MAX_RETRIES times."""
    last_err = None
    for i in range(MAX_RETRIES):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            last_err = e
            if i < MAX_RETRIES - 1:
                delay_s = RETRY_DELAYS_MS[i] / 1000.0
                time.sleep(delay_s)
    # All retries exhausted
    print(f"[watcher-write] DB lock, dropping event: {last_err}", file=sys.stderr)
    return None


def handle_pre_tool(event: dict):
    session_id = event.get("session_id", "")
    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})
    now_ms = int(time.time() * 1000)

    run_id = str(uuid.uuid4())

    # Compute preview for this tool
    inp_preview, _out_preview, redacted = compute_previews(tool_name, tool_input, None)

    def _write():
        conn = open_db(DB_PATH)
        cur = conn.cursor()

        # Upsert the run row
        cur.execute(
            """
            INSERT INTO agent_runs (id, agent_name, session_id, started_at,
                                    current_tool, current_tool_started_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                current_tool = excluded.current_tool,
                current_tool_started_at = excluded.current_tool_started_at
            """,
            (run_id, AGENT_NAME, session_id, now_ms, tool_name, now_ms),
        )

        # Fetch actual run id (may differ if INSERT was skipped due to conflict)
        actual_row = cur.execute(
            "SELECT id FROM agent_runs WHERE session_id = ?", (session_id,)
        ).fetchone()
        actual_run_id = actual_row[0] if actual_row else run_id

        cur.execute(
            """
            INSERT INTO agent_events (run_id, ts, kind, tool_name,
                                      tool_input_preview, input_redacted)
            VALUES (?, ?, 'pre_tool', ?, ?, ?)
            """,
            (actual_run_id, now_ms, tool_name, inp_preview, redacted),
        )
        conn.commit()
        conn.close()

    with_retry(_write)


def handle_post_tool(event: dict):
    session_id = event.get("session_id", "")
    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})
    tool_output = event.get("tool_response", None)
    now_ms = int(time.time() * 1000)

    _inp_preview, out_preview, redacted = compute_previews(tool_name, tool_input, tool_output)

    def _write():
        conn = open_db(DB_PATH)
        cur = conn.cursor()

        row = cur.execute(
            "SELECT id FROM agent_runs WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row:
            conn.close()
            return

        run_id = row[0]

        cur.execute(
            """
            INSERT INTO agent_events (run_id, ts, kind, tool_name,
                                      tool_output_preview, input_redacted)
            VALUES (?, ?, 'post_tool', ?, ?, ?)
            """,
            (run_id, now_ms, tool_name, out_preview, redacted),
        )

        # Increment tool call count, clear current_tool (tool completed)
        cur.execute(
            """
            UPDATE agent_runs SET
                total_tool_calls = total_tool_calls + 1,
                current_tool = NULL,
                current_tool_started_at = NULL
            WHERE id = ?
            """,
            (run_id,),
        )
        conn.commit()
        conn.close()

    with_retry(_write)


def handle_stop(event: dict):
    session_id = event.get("session_id", "")
    now_ms = int(time.time() * 1000)

    def _write():
        conn = open_db(DB_PATH)
        cur = conn.cursor()

        row = cur.execute(
            "SELECT id FROM agent_runs WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row:
            conn.close()
            return

        run_id = row[0]

        cur.execute(
            """
            UPDATE agent_runs SET
                ended_at = ?,
                exit_state = 'completed',
                current_tool = NULL,
                current_tool_started_at = NULL
            WHERE id = ?
            """,
            (now_ms, run_id),
        )

        cur.execute(
            "INSERT INTO agent_events (run_id, ts, kind) VALUES (?, ?, 'stop')",
            (run_id, now_ms),
        )

        conn.commit()
        conn.close()

    with_retry(_write)


def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return
        event = json.loads(raw)
    except Exception as e:
        print(f"[watcher-write] Failed to parse event: {e}", file=sys.stderr)
        return

    hook_type = event.get("hook_event_name") or event.get("event", "")

    if hook_type == "PreToolUse":
        handle_pre_tool(event)
    elif hook_type == "PostToolUse":
        handle_post_tool(event)
    elif hook_type == "Stop":
        handle_stop(event)
    # Ignore other event types silently


if __name__ == "__main__":
    main()
