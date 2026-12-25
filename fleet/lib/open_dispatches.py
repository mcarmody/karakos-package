"""Gate for restart-service.sh --when-idle=queue: what a restart must wait for.

Argus research dispatches are tracked only in the audit log, not in the build
queue, so a relay restart gated on build_queue alone kills them. The gate is
the union of two sources, keyed on dispatch id so one dispatch counted in both
is counted once:

  * build_queue rows in status in-flight (key: session_id, else id), and
  * logs/dispatch-audit.jsonl dispatches that are open (key: the dispatch id).

A dispatch is open from its dispatch_start line until a terminal event with the
same id. herald_shutdown closes everything (the relay restarted, so anything open
then is dead). Starts older than STALE_HOURS are dropped so a lost terminal line
cannot pin the gate forever.

The caller's own dispatch is excluded via AMOS_DISPATCH_ID, which the dispatch
runners export (invoke-task.sh, desktop-build-runner.sh) as the same id the
build_queue row carries in session_id. A caller that is not a dispatch leaves it
unset and nothing is excluded.

If the audit log cannot be read, the dispatch check fails open: its contribution
is 0, a `restart gate: dispatch check failed: <exception>` line goes to stderr,
and build_queue rows still count.

Usage:
  python3 lib/open_dispatches.py            -> audit-only gate count (no build_queue rows)
  python3 lib/open_dispatches.py --timeout  -> gate_timeout_s(), the --when-idle=queue give-up time
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

STALE_HOURS = 6                 # a dispatch_start older than this is dropped
GATE_TIMEOUT_PAD_S = 300        # the gate gives up STALE_HOURS plus this after it starts waiting
SELF_ENV = "AMOS_DISPATCH_ID"

TERMINAL_EVENTS = {
    "dispatch_complete",
    "dispatch_error",
    "dispatch_timeout",
    "dispatch_rejected",
    "dispatch_requeued",
}


def gate_timeout_s() -> int:
    return STALE_HOURS * 3600 + GATE_TIMEOUT_PAD_S


def _default_path() -> Path:
    ws = os.environ.get("AMOS_WORKSPACE")
    if ws:
        return Path(ws) / "logs" / "dispatch-audit.jsonl"
    return _paths.logs() / "dispatch-audit.jsonl"


def _parse_ts(raw):
    """Aware datetime, or None if unparseable (treated as fresh by the caller)."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def open_dispatches(path=None, now=None, max_age_s=STALE_HOURS * 3600) -> dict:
    """{dispatch_id: queue_id-or-None} for every dispatch open at `now`.

    Missing file -> {}. Unreadable file -> OSError.
    """
    p = Path(path) if path is not None else _default_path()
    if not p.exists():
        return {}
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    # id -> (parsed ts or None, queue_id or None); None ts = unparseable, kept as fresh
    open_ids = {}
    with p.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            event = rec.get("event")
            if event == "herald_shutdown":
                open_ids.clear()
                continue
            did = rec.get("id")
            if not did:
                continue
            if event == "dispatch_start":
                open_ids[did] = (_parse_ts(rec.get("ts")), rec.get("queue_id") or None)
            elif event in TERMINAL_EVENTS:
                open_ids.pop(did, None)

    cutoff = now.timestamp() - max_age_s
    return {
        did: qid
        for did, (ts, qid) in open_ids.items()
        if ts is None or ts.timestamp() >= cutoff
    }


def count_open(path=None, now=None, max_age_s=STALE_HOURS * 3600) -> int:
    """Number of open dispatches in the audit log. Missing file -> 0. Unreadable -> OSError."""
    return len(open_dispatches(path=path, now=now, max_age_s=max_age_s))


def gate_keys(in_flight_rows=(), path=None, now=None, self_id=None) -> set:
    """Dispatch keys the restart gate waits for, deduplicated and minus the caller.

    in_flight_rows: build_queue rows with status in-flight (dicts with id, session_id).
    A dispatch that is both a build_queue row and an open audit dispatch is one key:
    the audit start matches the row when its id is the row's session_id or id, or its
    queue_id is the row's id. self_id (the caller's AMOS_DISPATCH_ID) is dropped
    wherever it appears.
    """
    try:
        opened = open_dispatches(path=path, now=now)
    except Exception as exc:
        print(f"restart gate: dispatch check failed: {exc}", file=sys.stderr)
        opened = {}
    own = {str(self_id)} if self_id else set()
    # The caller's own audit start also names its build_queue row (queue_id). Follow it, so the
    # caller's row is excluded even if its session_id no longer holds the dispatch id.
    for did, qid in opened.items():
        if did in own and qid:
            own.add(qid)
    keys = set()
    seen = set()  # every id a build_queue row answers to, for dedupe
    for row in in_flight_rows:
        rid = str(row.get("id") or "")
        sid = str(row.get("session_id") or "")
        ids = {x for x in (rid, sid) if x}
        if ids & own:
            continue
        seen |= ids
        key = sid or rid
        if key:
            keys.add(key)
    for did, qid in opened.items():
        ids = {did} | ({qid} if qid else set())
        if ids & (own | seen):
            continue
        keys.add(did)
    return keys


def gate_count(in_flight_rows=(), path=None, now=None, self_id=None) -> int:
    return len(gate_keys(in_flight_rows, path=path, now=now, self_id=self_id))


if __name__ == "__main__":
    if sys.argv[1:] == ["--timeout"]:
        print(gate_timeout_s())
    else:
        print(gate_count(self_id=os.environ.get(SELF_ENV) or None))
