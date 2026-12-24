"""session_state.py — on-disk persistence for a session-scoped worker's
Claude Code resume id, across full process restarts.

specs/2026-09-14-crab-cavern-channel-split.md section 1 ("Session tracking")
calls for a per-(shard, session_key) store: "a child path under the owning
shard, e.g. state/sessions/<shard>/<session_key>.json — never a new
data/shards.json entry." This module is that store.

Why a file and not an in-memory dict on some long-lived object: a
session-scoped worker (e.g. amos-crab's #lounge session) is its own separate
`amos_supervisor.py --agent amos-crab --session-key <id>` OS process,
spun up on demand and torn down on idle (idle_timeout_tick/idle_teardown in
amos_supervisor.py) — there is no single long-lived process to hold this in
memory across that lifecycle. Whatever spawns the NEXT worker process for
this session_key (bin/hive-wake-watcher.py, widened for this spec) needs to
know the PREVIOUS process's session_id to pass `--resume-sid`, or it starts
fresh every single time and the conversation never continues.

The bare-agent case (no session_key configured — every shard before this
spec) never touches this module at all: amos_supervisor.py only calls it
when `args.session_key` is set.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

WORKSPACE_ROOT = Path(os.path.abspath(__file__)).parent.parent


def session_state_path(agent: str, session_key: str,
                        workspace: Optional[Path] = None) -> Path:
    ws = workspace or WORKSPACE_ROOT
    return ws / "state" / "sessions" / agent / f"{session_key}.json"


def load_session_state(agent: str, session_key: str,
                        workspace: Optional[Path] = None) -> dict:
    """Returns {} if there is no stored state yet, or the file is corrupt —
    a missing/bad file must read exactly like "no prior session", never
    raise, since main() calls this on every startup before anything else is
    set up."""
    p = session_state_path(agent, session_key, workspace)
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def save_session_state(agent: str, session_key: str, *,
                        session_id: Optional[str] = None,
                        persistent: Optional[bool] = None,
                        workspace: Optional[Path] = None,
                        extra: Optional[dict] = None) -> None:
    """Merges into whatever's already on disk (a caller that only knows
    session_id doesn't clobber a previously-recorded persistent flag) and
    always refreshes last_active. Best-effort: a write failure (disk full,
    permissions) is logged-shaped but never raised — losing the resume hint
    costs a fresh conversation next spawn, not a crashed supervisor.

    `extra`: optional additional keys merged in as-is (handoff-on-reset,
    2026-09-22: `last_context_tokens`, `fresh_next_wake`). Keyword-only and
    defaulted, so every existing caller (bin/hive-wake-watcher.py included)
    is unaffected."""
    p = session_state_path(agent, session_key, workspace)
    state = load_session_state(agent, session_key, workspace)
    if session_id is not None:
        state["session_id"] = session_id
    if persistent is not None:
        state["persistent"] = persistent
    if extra:
        state.update(extra)
    state["last_active"] = time.time()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(p)
    except OSError:
        pass


def stored_session_id(agent: str, session_key: str,
                       workspace: Optional[Path] = None) -> Optional[str]:
    """Convenience: just the resume id, or None. What main() calls to seed
    --resume-sid when the CLI flag wasn't explicitly passed."""
    return load_session_state(agent, session_key, workspace).get("session_id")
