#!/usr/bin/env python3
"""
Stop hook entry point — commitment enforcement (Layer A) + memory capture queue.

On each stop:
1. Skip tool_use / user_canceled stops.
2. For wired agents with a transcript, run the commitment regex catalog against
   the last 500 chars of the cleaned assistant text.
3. If a phrase matches and the per-session extension count < 2, emit a
   {"decision": "block", ...} JSON to extend the agent's turn.
4. Cap hit (count >= 2) or no match → fall through to the async memory-capture
   worker queue.

Spec: specs/commitment-enforcement-via-turn-extension.md
Author: Herald (scaffolded); Kothar (implementation)
"""

import fcntl
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

# ── paths ──────────────────────────────────────────────────────────────────────
WORKSPACE = _paths.home()
DATA_DIR = Path.home() / ".karakos" / "data"
QUEUE_DIR = DATA_DIR / "stop-hook-queue"
LOG_PATH = _paths.logs() / "stop-hook-capture.jsonl"
WORKER_PATH = WORKSPACE / "bin" / "stop-hook-worker.py"
AGENT_SERVER_DB = DATA_DIR / "agent-server.db"
COUNTER_FILE = DATA_DIR / "stop-hook-extensions.json"
AUDIT_LOG = _paths.data() / "extension-events.jsonl"

# ── shared lib ─────────────────────────────────────────────────────────────────
sys.path.insert(0, str(WORKSPACE / "bin" / "lib"))
from transcript import read_last_blocks  # noqa: E402

# ── constants ──────────────────────────────────────────────────────────────────
WIRED_AGENTS = {"amos", "herald", "chiron"}  # savras folded into amos 2026-05-04; pandora decommissioned 2026-09-21
SKIP_STOP_REASONS = {"tool_use", "user_canceled"}

# Smart apostrophe (RIGHT SINGLE QUOTATION MARK U+2019) for pattern parity.
_SMART_APOS = "’"
_AP = f"(?:'|{_SMART_APOS})?"  # optional apostrophe, straight or curly

# An "immediate" qualifier: now, right away, immediately, asap, shortly, or
# "in a {bit,moment,sec,second,minute}". Used to let phrases like "I'll handle
# that right away" or "I'll get to that shortly" trigger the same enforcement
# as the bare "...now" patterns.
_IMMEDIATE = (
    r"(?:now|right away|right now|immediately|asap|shortly|"
    r"in a (?:bit|moment|sec|second|minute))"
)

# Objects the commitment can target. Two flavors:
#   _PRONOUN     — that/it/this/them. Original ambiguity-tolerant form.
#   _NOUN_PHRASE — determiner-led 1–3-word noun phrase ("the build",
#                  "this deploy", "my staging migration").
# Pronouns are allowed in soft-commit forms where the immediate qualifier is
# optional. Noun phrases require an explicit immediate qualifier — otherwise
# trailing prepositional/temporal phrases ("at 3pm", "when ready") get absorbed
# into the noun and produce false positives. The original pronoun-only miss was
# "Starting the build now" slipping
# through; this expansion adds noun-phrase support while keeping the soft form
# narrow.
_PRONOUN = r"(?:that|it|this|them)"
_NOUN_PHRASE = r"(?:(?:the|this|that|my|our|a|an)\s+\w+(?:[\s-]\w+){0,2})"
_OBJECT = rf"(?:{_PRONOUN}|{_NOUN_PHRASE})"  # for hard-immediate patterns

COMMITMENT_PATTERNS = [
    re.compile(rf"\bI{_AP}ll work on {_OBJECT} {_IMMEDIATE}\b", re.I),
    # Soft-commit "Let me ..." — pronoun version allows missing immediate;
    # noun-phrase version requires it.
    re.compile(
        rf"\bLet me (?:do|handle|work on|tackle|check on|look at|investigate) "
        rf"(?:{_PRONOUN}(?: {_IMMEDIATE})?|{_NOUN_PHRASE} {_IMMEDIATE})"
        rf"\b\s*[.!]?\s*$",
        re.I | re.M,
    ),
    re.compile(
        rf"\b(?:I{_AP}m|I am) "
        r"(?:doing|going to do|handling|going to handle|going to work on) "
        rf"{_OBJECT} {_IMMEDIATE}\b",
        re.I,
    ),
    re.compile(rf"\bDoing {_OBJECT} {_IMMEDIATE}\b", re.I),
    # Soft-commit "I'll handle/tackle/start/begin ..." — pronoun version
    # allows missing immediate; noun-phrase version requires it.
    re.compile(
        rf"\bI{_AP}ll (?:handle|tackle|start|begin) "
        rf"(?:{_PRONOUN}(?: {_IMMEDIATE})?|{_NOUN_PHRASE} {_IMMEDIATE})"
        rf"\b\s*[.!]?\s*$",
        re.I | re.M,
    ),
    re.compile(
        rf"\bI{_AP}ll (?:get to|get on|look at|check on|investigate) "
        rf"(?:{_PRONOUN}(?: {_IMMEDIATE})?|{_NOUN_PHRASE} {_IMMEDIATE})"
        rf"\b\s*[.!]?\s*$",
        re.I | re.M,
    ),
    re.compile(rf"\bStarting {_OBJECT} {_IMMEDIATE}\b", re.I),
    re.compile(r"^\s*On it[.!]?\s*$", re.I | re.M),
    # Bare immediate adverbials at end of message:
    # "...right away.", "...shortly.", "Sure thing — immediately!"
    # Allow common pre-clause separators: sentence end, dash, em-dash, comma,
    # semicolon, colon.
    re.compile(
        r"(?:^|[.!?,;:\-–—]\s+)(?:right away|immediately|asap|shortly|"
        r"in a (?:bit|moment|sec|second|minute))[.!]?\s*$",
        re.I | re.M,
    ),
]


# ── helpers ────────────────────────────────────────────────────────────────────

def _log(event: dict) -> None:
    """Append a JSON line to the capture log. Best-effort; never raises."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        event["ts"] = datetime.now(timezone.utc).isoformat()
        with LOG_PATH.open("a") as f:
            f.write(json.dumps(event) + "\n")
    except Exception:
        pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _agent_for_session(session_id: str) -> str | None:
    """Look up which agent owns this session_id. Returns None if not found."""
    if not session_id or not AGENT_SERVER_DB.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{AGENT_SERVER_DB}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute(
                "SELECT agent FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return row[0] if row else None
        finally:
            conn.close()
    except Exception:
        return None


def strip_blockquotes_and_fences(text: str) -> str:
    """Remove fenced blocks, inline code, double-quoted spans, and blockquotes.

    Without inline/quoted stripping, agents who QUOTE an example commitment
    in their prose ("Starting the build now") fire the catalog on their own
    description — a self-referential false positive. The 2026-04-27 noun-phrase
    expansion made this much more likely; this strip is what keeps it sane.
    """
    # Remove fenced code blocks (including their content).
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    # Remove inline `code` spans.
    text = re.sub(r"`[^`\n]+`", "", text)
    # Remove "double-quoted" spans (straight or curly). Used for quoting the
    # other party's words or example phrases.
    text = re.sub(r'"[^"\n]+"', "", text)
    text = re.sub(r"“[^”\n]+”", "", text)
    # Remove blockquote lines.
    lines = [ln for ln in text.split("\n") if not ln.lstrip().startswith(">")]
    return "\n".join(lines)


def _gc_counter_data(data: dict) -> dict:
    """
    Prune stale per-session entries (last_extension_ts >24h old).
    Prune __capped__ entries whose session_id no longer has a per-session entry.
    Mutates and returns data.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    stale = []
    for k, v in list(data.items()):
        if k == "__capped__":
            continue
        if isinstance(v, dict):
            ts_str = v.get("last_extension_ts")
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str)
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if ts < cutoff:
                        stale.append(k)
                except Exception:
                    pass
    for k in stale:
        del data[k]

    # Prune __capped__ entries whose session_id is no longer present.
    live_sessions = {k for k in data if k != "__capped__"}
    capped = data.get("__capped__", [])
    if isinstance(capped, list):
        data["__capped__"] = [
            e for e in capped
            if isinstance(e, str) and ":" in e and e.split(":", 1)[0] in live_sessions
        ]
    return data


def load_counter(session_id: str, extensions_file: Path = None) -> dict:
    """
    Load per-session counter state.
    Returns {count: 0, user_id: None, last_extension_ts: None} for missing/parse errors.
    Never returns None.

    extensions_file: override COUNTER_FILE (for testing).
    """
    default = {"count": 0, "user_id": None, "last_extension_ts": None}
    counter_file = extensions_file if extensions_file is not None else COUNTER_FILE
    if not counter_file.exists():
        return dict(default)
    try:
        with open(counter_file, "r") as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            try:
                data = json.load(f)
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
        if not isinstance(data, dict):
            return dict(default)
        entry = data.get(session_id, default)
        if not isinstance(entry, dict):
            return dict(default)
        return {
            "count": int(entry.get("count", 0)),
            "user_id": entry.get("user_id", None),
            "last_extension_ts": entry.get("last_extension_ts", None),
        }
    except Exception:
        return dict(default)


def save_counter(
    session_id: str, counter_state: dict, extensions_file: Path = None
) -> None:
    """
    Save per-session counter to the shared JSON file under exclusive flock.

    extensions_file: override COUNTER_FILE (for testing).
    """
    counter_file = extensions_file if extensions_file is not None else COUNTER_FILE
    counter_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        # NB: must NOT use "a+" mode here — O_APPEND forces every write() to
        # the true end-of-file regardless of seek()/truncate(), so a
        # truncate-then-rewrite under flock can still land after another
        # writer's bytes and concatenate JSON blobs instead of overwriting.
        fd = os.open(counter_file, os.O_RDWR | os.O_CREAT, 0o644)
        with os.fdopen(fd, "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                f.seek(0)
                raw = f.read()
                try:
                    data = json.loads(raw) if raw.strip() else {}
                except json.JSONDecodeError:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                data = _gc_counter_data(data)
                data[session_id] = counter_state
                f.seek(0)
                f.truncate()
                json.dump(data, f)
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
    except Exception:
        pass


def append_audit_log(event: dict, audit_log: Path = None) -> None:
    """
    Append one event to the extension-events.jsonl audit log.

    audit_log: override AUDIT_LOG (for testing).
    """
    log_path = audit_log if audit_log is not None else AUDIT_LOG
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(event) + "\n")
    except Exception:
        pass


def _quote_with_context(tail: str, m: re.Match, context_chars: int = 40) -> str:
    """Return matched text plus up to context_chars chars before and after."""
    start = max(0, m.start() - context_chars)
    end = min(len(tail), m.end() + context_chars)
    return tail[start:end].strip()


def continuation_prompt(m: re.Match, tail: str, count: int) -> str:
    """Build the turn-extension continuation prompt string."""
    quote = _quote_with_context(tail, m)
    return (
        f'You committed in your previous reply:\n\n'
        f'"{quote}"\n\n'
        f'Continue with that work now. Do not re-acknowledge the commitment, '
        f'do not restate it, do not explain that you intend to do it — execute it. '
        f'If the work requires tools, call them. If you cannot proceed '
        f'(missing input, blocked dependency), state the specific blocker in one line.\n\n'
        f'(Automated turn extension {count}/2 to enforce immediate commitments.)'
    )


# ── testable pre-pass entry point ──────────────────────────────────────────────

def run_commitment_prepass(
    session_id: str,
    stop_reason: str,
    transcript_path: Path,
    extensions_file: Path = None,
    audit_log: Path = None,
    agent: str = None,
) -> dict | None:
    """
    Run Layer-A commitment pre-pass against a single stop event.

    Returns {"decision": "block", "reason": "..."} to extend the turn,
    or None to fall through to the normal queue path.

    agent: override DB lookup (useful in tests where agent-server.db is absent).
    extensions_file / audit_log: override production paths for tests.
    """
    if stop_reason in SKIP_STOP_REASONS:
        return None

    resolved_agent = agent if agent is not None else _agent_for_session(session_id)
    if not resolved_agent or resolved_agent not in WIRED_AGENTS:
        return None

    _user_text, asst_text, _user_ts, user_id = read_last_blocks(transcript_path)
    if not asst_text or not user_id:
        return None

    asst_clean = strip_blockquotes_and_fences(asst_text)
    tail = asst_clean[-500:]

    counter_state = load_counter(session_id, extensions_file)
    if counter_state.get("user_id") != user_id:
        counter_state = {"count": 0, "user_id": user_id, "last_extension_ts": None}

    for pattern in COMMITMENT_PATTERNS:
        m = pattern.search(tail)
        if m:
            if counter_state["count"] >= 2:
                _log({
                    "stage": "hook",
                    "decision": "cap_hit",
                    "agent": resolved_agent,
                    "session_id": session_id,
                    "user_id": user_id,
                    "quote": m.group(),
                })
                break  # cap hit; fall through

            counter_state["count"] += 1
            counter_state["last_extension_ts"] = now_iso()
            save_counter(session_id, counter_state, extensions_file)

            append_audit_log(
                {
                    "ts": now_iso(),
                    "kind": "extension_block",
                    "agent": resolved_agent,
                    "session_id": session_id,
                    "user_id": user_id,
                    "quote": m.group(),
                    "extension": counter_state["count"],
                },
                audit_log,
            )

            return {
                "decision": "block",
                "reason": continuation_prompt(m, tail, counter_state["count"]),
            }

    return None


# ── idle watcher ────────────────────────────────────────────────────────────────

IDLE_WATCHER_AGENTS: set[str] = set()  # disabled 2026-05-05: repeated context-loss
# Was {"amos"}. Idle-watcher fired schedule-clear every ~10min, wiping Amos
# context mid-conversation. Re-enabling
# requires a programmatic guard against firing while a session is mid-task,
# not just a behavioral promise.


def _kick_idle_watcher(session_id: str, agent: str) -> None:
    """Reset the per-agent idle watcher: kill any in-flight watcher, spawn fresh.

    Single-watcher invariant maintained by flock on the lock file. The watcher
    script itself double-checks via the pidfile after it wakes so an aborted
    kill (e.g., the old watcher already past the pidfile-update point) still
    can't double-poke.
    """
    if agent not in IDLE_WATCHER_AGENTS:
        return

    state_dir = _paths.state()
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / f"{agent}-watcher.lock"
    pid_path = state_dir / f"{agent}-watcher.pid"
    watcher_path = WORKSPACE / "bin" / f"{agent}-idle-watcher.sh"

    if not watcher_path.exists():
        return

    try:
        with open(lock_path, "w") as lockf:
            try:
                fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # Another stop-hook is mid-spawn; let it win.
                return

            # Kill predecessor if alive.
            if pid_path.exists():
                try:
                    old_pid = int(pid_path.read_text().strip())
                    os.kill(old_pid, signal.SIGTERM)
                except (ValueError, ProcessLookupError, PermissionError, OSError):
                    pass

            # Spawn fresh watcher.
            proc = subprocess.Popen(
                ["/bin/bash", str(watcher_path), session_id],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
            pid_path.write_text(str(proc.pid))

            _log({
                "stage": "idle_watcher",
                "decision": "kicked",
                "agent": agent,
                "session_id": session_id,
                "watcher_pid": proc.pid,
            })
    except Exception as e:
        _log({
            "stage": "idle_watcher",
            "decision": "error",
            "error": str(e),
            "agent": agent,
        })


# ── main ───────────────────────────────────────────────────────────────────────

def main() -> int:
    # Ensure both data directories exist at startup.
    Path.home().joinpath(".karakos", "data").mkdir(parents=True, exist_ok=True)
    Path.home().joinpath(".karakos", "workspace", "data").mkdir(parents=True, exist_ok=True)

    try:
        raw = sys.stdin.read()
        if not raw.strip():
            _log({"stage": "hook", "decision": "skipped", "reason": "empty_payload"})
            return 0

        payload = json.loads(raw)
        session_id = payload.get("session_id") or ""
        stop_reason = payload.get("stop_reason") or ""

        # Cheap pre-skip: tool_use = mid-turn, user_canceled = agent stopped by user.
        if stop_reason in SKIP_STOP_REASONS:
            _log({
                "stage": "hook",
                "decision": "skipped",
                "reason": stop_reason,
                "session_id": session_id,
            })
            return 0

        # Commitment regex pre-pass (Layer A) — delegated to run_commitment_prepass
        # so the testable entry point and production path can't drift apart.
        transcript_path_str = payload.get("transcript_path") or ""
        if transcript_path_str:
            result = run_commitment_prepass(
                session_id=session_id,
                stop_reason=stop_reason,
                transcript_path=Path(transcript_path_str),
            )
            if result is not None:
                print(json.dumps(result))
                _log({
                    "stage": "hook",
                    "decision": "blocked",
                    "session_id": session_id,
                })
                return 0

        # Fall through: queue the payload for the detached memory-capture worker.
        QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        sid_short = session_id[:8] if session_id else uuid.uuid4().hex[:8]
        queue_file = QUEUE_DIR / f"{ts}_{sid_short}_{uuid.uuid4().hex[:6]}.json"
        # A Gemini session is not in the karakos-host files the worker looks in; its env names the shard.
        if os.environ.get("KARAKOS_SHARD"):
            payload["host_key"] = os.environ["KARAKOS_SHARD"]
        payload["queued_at"] = datetime.now(timezone.utc).isoformat()
        queue_file.write_text(json.dumps(payload))

        if not WORKER_PATH.exists():
            _log({
                "stage": "hook",
                "decision": "error",
                "reason": "worker_missing",
                "worker_path": str(WORKER_PATH),
            })
            return 0

        subprocess.Popen(
            ["python3", str(WORKER_PATH), str(queue_file)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )

        _log({
            "stage": "hook",
            "decision": "queued",
            "session_id": session_id,
            "queue_file": queue_file.name,
        })

        # Kick the idle watcher (cheap; gated to amos session by agent lookup).
        agent = _agent_for_session(session_id) if session_id else None
        if agent:
            _kick_idle_watcher(session_id, agent)

        return 0

    except Exception as e:
        _log({
            "stage": "hook",
            "decision": "error",
            "reason": "exception",
            "error": str(e),
            "traceback": traceback.format_exc(),
        })
        return 0


if __name__ == "__main__":
    sys.exit(main())
