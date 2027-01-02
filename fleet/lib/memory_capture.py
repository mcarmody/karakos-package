"""Memory capture after turns: the per-session switch, the review window and the transcript text.

bin/stop-hook-worker.py runs after every finished turn. Every TURNS_PER_REVIEW turns of one session it
reviews ALL turns since that session's last review and writes what they say to the knowledge graph.
Spec: specs/2026-12-24-memory-capture-ten-turns.md.

Switch: state/memory-capture.json (gitignored, one per host), {key: {"enabled": bool, "ts"}}. Keys, most
specific first:
  id:<session id>        one session, whatever started it
  <agent>::<channel id>  one channel session (sys_session_scope.override_key)
  <agent>                the agent's primary session
  <agent>::*             every session of the agent
  *                      every session on this host
then on for every agent (principal, 2026-12-24). A session no
agent owns (a build, a script) is off, and has no agent keys: only id: and * reach it.
A missing or corrupt file means the defaults.

Window: state/memory-capture/<session id>.json, {"cursor": byte offset, "path", "key", "failures"}. The
cursor moves only after a review is stored, so a failed review is retried with the same turns plus the new
ones. While a session is off the cursor follows the end of the file: turns taken while off are never read.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
from sys_session_scope import override_key  # noqa: E402

STATE_DIR = _paths.state() / "memory-capture"
SWITCH_PATH = _paths.state() / "memory-capture.json"

TURNS_PER_REVIEW = 10
# A session that stopped short of ten turns is reviewed once it has been quiet this long.
IDLE_FLUSH_SEC = 6 * 3600
STATE_MAX_AGE_SEC = 30 * 86400
# Row types that carry the conversation. Claude Code also writes `api-request-blob` rows, which repeat a
# message or a tool result that already has its own row.
ROW_TYPES = frozenset({"user", "assistant", "attachment", None})

# Messages are never shortened. Tool traffic is: the head and tail of each input and output.
MEMORY_TOOLS = frozenset({"graph_memory", "memory", "graph"})     # their results are facts the graph already holds
TOOL_INPUT_CHARS = 2000
TOOL_OUTPUT_HEAD = 1500
TOOL_OUTPUT_TAIL = 500
# One model call reads at most this much; a longer window is read in several calls.
CHUNK_CHARS = 400_000

_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>\s*", re.S)
_COMPACT_PREFIX = "This session is being continued from a previous conversation"
_INTERRUPT_PREFIX = "[Request interrupted by user"
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


# -- switch ---------------------------------------------------------------------------------------

def load_switches() -> dict:
    try:
        d = json.loads(SWITCH_PATH.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


@contextlib.contextmanager
def _locked(path: Path, blocking: bool = True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)


def set_switch(key: str, enabled: Optional[bool]) -> None:
    """Turn capture on or off for `key`; None removes the entry, so the next key down decides."""
    if not key or not isinstance(key, str):
        raise ValueError("a switch key is required")
    with _locked(SWITCH_PATH.with_name(".memory-capture.lock")):
        d = load_switches()
        if enabled is None:
            d.pop(key, None)
        else:
            d[key] = {"enabled": bool(enabled), "ts": datetime.now(timezone.utc).isoformat()}
        _write_json(SWITCH_PATH, d)


def split_host_key(host_key: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """karakos-host key `<agent>` or `<agent>__<channel>` -> (agent, channel or None)."""
    if not isinstance(host_key, str) or not host_key:
        return None, None
    agent, _, channel = host_key.partition("__")
    return (agent or None), (channel or None)


def is_enabled(session_id: str = "", agent: Optional[str] = None, channel: Optional[str] = None,
               switches: Optional[dict] = None) -> tuple[bool, str]:
    """(on?, the key that decided, or "default")."""
    d = load_switches() if switches is None else switches
    keys = [f"id:{session_id}"] if session_id else []
    if agent:
        keys += [override_key(agent, channel), f"{agent}::*"]
    keys.append("*")
    for k in keys:
        e = d.get(k)
        if isinstance(e, dict) and isinstance(e.get("enabled"), bool):
            return e["enabled"], k
    return bool(agent), "default"


# -- window ---------------------------------------------------------------------------------------

def state_path(session_id: str) -> Optional[Path]:
    return STATE_DIR / f"{session_id}.json" if _SAFE_ID.fullmatch(session_id or "") else None


def session_lock(session_id: str, blocking: bool = True):
    return _locked(STATE_DIR / f".{session_id}.lock", blocking)


def load_window(session_id: str) -> Optional[dict]:
    p = state_path(session_id)
    try:
        d = json.loads(p.read_text()) if p else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("cursor"), int) else None


def save_window(session_id: str, cursor: int, path, key, failures: int = 0) -> None:
    p = state_path(session_id)
    if p:
        _write_json(p, {"cursor": cursor, "path": str(path), "key": key, "failures": failures})


def idle_windows(now: Optional[float] = None) -> list[tuple[str, dict]]:
    """Sessions with a window whose transcript has been quiet for IDLE_FLUSH_SEC. Removes state whose
    transcript is gone or older than STATE_MAX_AGE_SEC."""
    now = time.time() if now is None else now
    out = []
    for p in sorted(STATE_DIR.glob("*.json")) if STATE_DIR.is_dir() else []:
        sid = p.stem
        w = load_window(sid)
        try:
            st = os.stat(w["path"]) if w else None
        except (OSError, KeyError):
            st = None
        if st is None or (now - st.st_mtime > STATE_MAX_AGE_SEC and st.st_size <= w["cursor"]):
            p.unlink(missing_ok=True)
            (STATE_DIR / f".{sid}.lock").unlink(missing_ok=True)
            continue
        if now - st.st_mtime >= IDLE_FLUSH_SEC and st.st_size > w["cursor"]:
            out.append((sid, w))
    return out


# -- transcript -----------------------------------------------------------------------------------

def _rows(path, start: int = 0):
    """(offset, next offset, row) for each complete JSON line from byte `start`."""
    with open(path, "rb") as f:
        f.seek(start)
        off = start
        for raw in f:
            if not raw.endswith(b"\n"):
                return  # still being written
            end = off + len(raw)
            try:
                row = json.loads(raw)
            except ValueError:
                row = None
            yield off, end, row if isinstance(row, dict) else {}
            off = end


def _clean(text) -> str:
    return _REMINDER_RE.sub("", text).strip() if isinstance(text, str) else ""


def _blocks(row: dict) -> tuple[Optional[str], list]:
    m = row.get("message") if isinstance(row.get("message"), dict) else row
    c = m.get("content")
    if isinstance(c, str):
        c = [{"type": "text", "text": c}]
    return m.get("role"), [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def _slim(text: str, head: int, tail: int = 0) -> str:
    if len(text) <= head + tail:
        return text
    return f"{text[:head]}\n[... {len(text) - head - tail} characters of tool traffic left out ...]\n" + \
        (text[-tail:] if tail else "")


def _tool_output(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, list):
        c = "\n".join(b.get("text", "") if b.get("type") == "text" else f"[{b.get('type')}]"
                      for b in c if isinstance(b, dict))
    return _clean(c)


def render_row(row: dict) -> tuple[list[str], bool]:
    """(text pieces of one transcript row, does it open a turn?). Skipped: copies of a request, helper-agent
    rows, injected context, the summary a compaction writes (its turns were already reviewed) and pictures."""
    if row.get("type") not in ROW_TYPES or row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary"):
        return [], False
    att = row.get("attachment")
    if isinstance(att, dict):
        p = att.get("prompt")
        if att.get("type") == "queued_command":
            if isinstance(p, list):
                p = "\n".join(b.get("text", "") for b in p if isinstance(b, dict))
            p = _clean(p)
            return ([f"MESSAGE (arrived during the turn):\n{p}"] if p else []), False
        return [], False
    role, blocks = _blocks(row)
    out, opens = [], False
    for b in blocks:
        kind = b.get("type")
        if kind == "text":
            t = _clean(b.get("text"))
            if not t or (role == "user" and t.startswith((_COMPACT_PREFIX, _INTERRUPT_PREFIX))):
                continue
            if role == "user":
                opens = True
                out.append(f"MESSAGE:\n{t}")
            elif role == "assistant":
                out.append(f"AGENT:\n{t}")
        elif kind == "tool_use":
            out.append(f"TOOL CALL {b.get('name')}:\n" +
                       _slim(json.dumps(b.get("input"), ensure_ascii=False), TOOL_INPUT_CHARS))
        elif kind == "tool_result":
            t = _tool_output(b)
            if t:
                out.append("TOOL OUTPUT:\n" + _slim(t, TOOL_OUTPUT_HEAD, TOOL_OUTPUT_TAIL))
    return out, opens


def _is_memory_lookup(name) -> bool:
    return str(name or "").split("__")[-1] in MEMORY_TOOLS


def _without_echoes(row: dict, lookups: set) -> dict:
    """The row without the results of memory lookups: those facts are saved already, and automatic recall would
    otherwise feed its own words back into the graph. `lookups` collects the ids of the calls."""
    role, blocks = _blocks(row)
    lookups.update(b.get("id") for b in blocks if b.get("type") == "tool_use" and _is_memory_lookup(b.get("name")))
    if not any(b.get("type") == "tool_result" and b.get("tool_use_id") in lookups for b in blocks):
        return row
    kept = [b for b in blocks if not (b.get("type") == "tool_result" and b.get("tool_use_id") in lookups)]
    return {**row, "message": {"role": role, "content": kept}}


def last_turn_start(path) -> int:
    """Byte offset of the newest turn: where a session seen for the first time begins."""
    start = 0
    for off, _end, row in _rows(path):
        if render_row(row)[1]:
            start = off
    return start


def read_window(path, cursor: int) -> dict:
    """{"turns": [text, ...], "end": offset, "since": first timestamp}. A shrunken file starts over."""
    if os.path.getsize(path) < cursor:
        cursor = last_turn_start(path)
    turns: list[list[str]] = []
    end, since, count = cursor, None, 0
    lookups: set = set()
    for _off, end, row in _rows(path, cursor):
        pieces, opens = render_row(_without_echoes(row, lookups))
        if not pieces:
            continue
        since = since or row.get("timestamp")
        if opens:
            count += 1
        if opens or not turns:
            turns.append([f"=== turn, {row.get('timestamp') or 'time unknown'} ==="])
        turns[-1] += pieces
    return {"turns": ["\n\n".join(t) for t in turns], "count": count, "end": end, "since": since}


def chunks(turns: list[str], limit: int = CHUNK_CHARS) -> list[str]:
    """Whole turns packed up to `limit`; a turn longer than that is split, never cut short."""
    out, cur = [], ""
    for t in turns:
        for i in range(0, len(t), limit):
            piece = t[i:i + limit]
            if cur and len(cur) + len(piece) + 2 > limit:
                out.append(cur)
                cur = ""
            cur = f"{cur}\n\n{piece}" if cur else piece
    return out + ([cur] if cur else [])
