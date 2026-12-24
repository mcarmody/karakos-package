#!/usr/bin/env python3
"""Retention prune for the append-only audit stores (KARAKOS AUDIT I5).

~/.karakos/data/audit.db (lib/audit.py `events`) and
~/.karakos/data/mcp-tools-audit.db (`agent_tool_events`, written by
bin/claude-agent-server.py) had no DELETE anywhere: on 2026-09-26 audit.db held
89,650 rows since 2026-04-15 (60 MB, ~11 MB/month), 60,857 of them older than
90 days. `tool_calls` in the same mcp DB already self-prunes at 7 days
(mcp/amos-tools-server.py::_cleanup_audit_db) and is left alone.

Keeps AUDIT_KEEP_DAYS (default 90) of rows per table. No VACUUM: freed pages
are reused by SQLite, which stops the growth, and a VACUUM rewrites a live,
served file — that needs a quiet window nobody has scheduled (audit card note,
2026-09-18). One line per table to stdout so the hygiene log records what went.

Run from bin/cc-nightly-hygiene.sh step 11 (Pi, 01:00). Safe to run anywhere:
a missing DB or table is skipped, not an error.
"""
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

KEEP_DAYS = int(os.environ.get("AUDIT_KEEP_DAYS", "90"))
DATA_DIR = os.path.expanduser(os.environ.get("KARAKOS_DATA_DIR", "~/.karakos/data"))

# (db file, table, timestamp column). Both columns hold ISO-8601 text that
# starts YYYY-MM-DDTHH:MM:SS, so a text compare against the same prefix works
# regardless of the trailing +00:00 / Z / fraction the two writers differ on.
TARGETS = [
    ("audit.db", "events", "ts"),
    ("mcp-tools-audit.db", "agent_tool_events", "timestamp"),
]


def prune(db_path: str, table: str, col: str, cutoff: str) -> tuple[int, int] | None:
    if not os.path.exists(db_path):
        return None
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            return None
        cur = conn.execute(f"DELETE FROM {table} WHERE {col} < ?", (cutoff,))
        deleted = cur.rowcount
        conn.commit()
        remaining = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return deleted, remaining
    finally:
        conn.close()


def main() -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    rc = 0
    for db, table, col in TARGETS:
        path = os.path.join(DATA_DIR, db)
        try:
            result = prune(path, table, col, cutoff)
        except sqlite3.Error as e:
            print(f"[{now}] {db}.{table}: FAILED {e}")
            rc = 1
            continue
        if result is None:
            print(f"[{now}] {db}.{table}: absent, skipped")
            continue
        deleted, remaining = result
        size_mb = os.path.getsize(path) / 1e6
        print(f"[{now}] {db}.{table}: keep {KEEP_DAYS}d (< {cutoff}), removed {deleted}, {remaining} remain, file {size_mb:.1f} MB")
    return rc


if __name__ == "__main__":
    sys.exit(main())
