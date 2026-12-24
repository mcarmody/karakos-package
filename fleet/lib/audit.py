"""
Unified audit log writer.

All agent actions are captured by infrastructure (agent-server, herald-relay, mcp-server)
and written to a single SQLite database. Agents never write directly to the log.
This module provides the shared writer interface.
"""

import os
import json
import sqlite3
import threading
import time
import secrets
from datetime import datetime, timezone
from typing import Optional, Dict, Any

AUDIT_DB = os.path.expanduser("~/.karakos/data/audit.db")
FALLBACK_LOG = "/tmp/audit-fallback.log"

# Monotonic ULID counter for same-millisecond events
_ulid_last_ts = 0
_ulid_counter = 0
_ulid_lock = threading.Lock()


def _get_conn() -> sqlite3.Connection:
    """Get a connection to the audit database with WAL mode enabled."""
    os.makedirs(os.path.dirname(AUDIT_DB), exist_ok=True)
    conn = sqlite3.connect(AUDIT_DB, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _ulid() -> str:
    """Generate a monotonic ULID: timestamp + counter + random.

    Ensures lexicographic sortability even for multiple events within the same
    millisecond (common during stream parsing). Format: 12 hex (timestamp) +
    4 hex (counter) + 10 hex (random) = 26 chars.

    Thread-safe via lock (low contention — each process typically single-threaded,
    but protects against edge cases per Nakir review N1).

    ULID format: [timestamp:12][counter:4][random:10]
    """
    global _ulid_last_ts, _ulid_counter
    with _ulid_lock:
        ts = int(time.time() * 1000)
        if ts == _ulid_last_ts:
            _ulid_counter += 1
        else:
            _ulid_last_ts = ts
            _ulid_counter = 0
        rand = secrets.token_hex(5)
        return f"{ts:012x}{_ulid_counter:04x}{rand}"


def init_db():
    """Initialize the audit database with schema versioning.

    Safe to call multiple times. Supports future migrations via schema_version table.
    """
    conn = _get_conn()
    try:
        # Create schema version tracking table
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)")
        cursor = conn.execute("SELECT version FROM schema_version ORDER BY version DESC LIMIT 1")
        row = cursor.fetchone()
        current_version = row[0] if row else 0

        # v1 schema (initial)
        if current_version < 1:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    ts TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT,
                    detail TEXT,
                    metadata TEXT,
                    source TEXT NOT NULL,
                    session_id TEXT,
                    duration_ms INTEGER,
                    success INTEGER DEFAULT 1,
                    error_msg TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
                CREATE INDEX IF NOT EXISTS idx_events_action ON events(action);
                CREATE INDEX IF NOT EXISTS idx_events_agent_ts ON events(agent, ts);
                CREATE INDEX IF NOT EXISTS idx_events_source ON events(source);
                CREATE INDEX IF NOT EXISTS idx_events_session_id ON events(session_id);
            """)
            conn.execute("INSERT INTO schema_version (version) VALUES (1)")

        # Future migrations (v2, v3, etc.) go here
        # if current_version < 2:
        #     conn.execute("ALTER TABLE events ADD COLUMN new_field TEXT")
        #     conn.execute("INSERT INTO schema_version (version) VALUES (2)")

        conn.commit()
    finally:
        conn.close()


def _truncate_metadata(metadata: Dict[str, Any], max_bytes: int = 4096) -> str:
    """Truncate metadata dict before serialization to avoid wasted CPU.

    Returns JSON string with large values truncated and "..." indicator.
    """
    if not metadata:
        return None

    result = {}
    for k, v in metadata.items():
        if isinstance(v, str) and len(v) > 500:
            result[k] = v[:497] + "..."
        elif isinstance(v, (list, dict)):
            serialized_v = json.dumps(v, default=str)
            if len(serialized_v) > 1000:
                result[k] = "[truncated]"
            else:
                result[k] = v
        else:
            result[k] = v

    serialized = json.dumps(result, default=str)
    if len(serialized) > max_bytes:
        return serialized[:max_bytes - 3] + "..."
    return serialized


def log_event(
    agent: str,
    action: str,
    target: Optional[str] = None,
    detail: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    source: str = "unknown",
    session_id: Optional[str] = None,
    duration_ms: Optional[int] = None,
    success: bool = True,
    error_msg: Optional[str] = None,
) -> bool:
    """
    Write one event to the unified audit log.

    Non-blocking, never raises. Returns True if write succeeded, False otherwise.
    Audit failures are logged to stderr so we know if the system is broken.

    Args:
        agent: Agent name (amos, herald, chiron, kothar, nakir, etc.). Defaults to "unknown" if None/empty.
        action: Action type (tool_use, file_read, message_sent, discord_post, etc.)
        target: What was acted on (file path, channel name, tool name, etc.)
        detail: One-line human-readable summary (truncated with "..." if >500 chars)
        metadata: Structured data dict (tool args, message preview, etc.)
        source: Which component logged this (agent-server, herald-relay, mcp-server)
        session_id: Agent session ID if available
        duration_ms: How long the action took (milliseconds)
        success: Whether the action succeeded
        error_msg: If failed, why

    Returns:
        bool: True if logged successfully, False otherwise (logged to stderr on failure)
    """
    import sys

    # Normalize agent field (never allow None/empty)
    if not agent:
        agent = "unknown"

    try:
        conn = _get_conn()
        try:
            conn.execute(
                "INSERT INTO events (id, ts, agent, action, target, detail, metadata, source, session_id, duration_ms, success, error_msg) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _ulid(),
                    datetime.now(timezone.utc).isoformat(),
                    agent,
                    action,
                    target,
                    detail[:497] + "..." if detail and len(detail) > 500 else detail,
                    _truncate_metadata(metadata) if metadata else None,
                    source,
                    session_id,
                    duration_ms,
                    1 if success else 0,
                    str(error_msg)[:500] if error_msg else None,
                ),
            )
            conn.commit()
            return True
        finally:
            conn.close()
    except Exception as e:
        # Log to stderr so we know the audit system is broken
        msg = f"[AUDIT_FAILURE] {agent} {action} {target}: {e}"
        try:
            print(msg, file=sys.stderr)
        except OSError:
            pass
        # Write to fallback log file as last-resort record
        try:
            with open(FALLBACK_LOG, "a") as f:
                f.write(f"{datetime.now(timezone.utc).isoformat()} {msg}\n")
        except OSError:
            pass  # Truly silent — nothing left to try
        return False


# Initialize database on module import
init_db()
