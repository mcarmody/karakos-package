"""Per-session override of the 4h token-budget hold.

A host that is over its shard's `token_budget_4h` holds every claim, control rows included, so a
`/budget` command cannot travel through the queue like `/effort`. The slash handler writes this
host-local state file directly (bin/token-budget-override.py, run over _shard_run) and the host's
gate (`karakos_host._token_budget_held`) re-reads it on every tick.

File: state/token-budget-override.json (gitignored), {key: {"enabled", "millions", "ts"}}.
Key = sys_session_scope.override_key(shard, session_key): `<shard>::<session key>` for a
session_workers session, the plain shard for its primary/default session.

Every read fails open: a missing or corrupt file means no override. Writes are atomic.
"""
from __future__ import annotations

import json
import math
import os
import pathlib
from datetime import datetime, timezone
from typing import Optional
import sys

_LIB_DIR = str(pathlib.Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

from sys_session_scope import override_key

WORKSPACE = pathlib.Path(os.environ.get("WORKSPACE") or pathlib.Path(os.path.abspath(__file__)).parent.parent)
PATH = (pathlib.Path(os.environ["WORKSPACE"]) if os.environ.get("WORKSPACE") else _paths.home()) / "state" / "token-budget-override.json"

MIN_MILLIONS = 1
MAX_MILLIONS = 1000


def validate_millions(millions) -> float:
    """A finite number in [MIN_MILLIONS, MAX_MILLIONS], else ValueError (message is user-facing)."""
    if isinstance(millions, bool) or not isinstance(millions, (int, float)) or not math.isfinite(millions) \
            or not (MIN_MILLIONS <= millions <= MAX_MILLIONS):
        raise ValueError(f"millions must be a number from {MIN_MILLIONS} to {MAX_MILLIONS}, got {millions!r}")
    return millions


def load_all() -> dict:
    """Every override, {} on a missing/corrupt file (fail open: no override)."""
    try:
        d = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _clean(entry) -> Optional[dict]:
    """A well-formed entry as {"enabled": bool, "millions": float|None}, else None (ignored)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("enabled"), bool):
        return None
    m = entry.get("millions")
    if m is not None:
        try:
            m = validate_millions(m)
        except ValueError:
            m = None
    return {"enabled": entry["enabled"], "millions": m, "ts": entry.get("ts")}


def get(key: str) -> Optional[dict]:
    return _clean(load_all().get(key))


def effective(shard: str, session_key: Optional[str], default_session: bool = False) -> Optional[dict]:
    """The override that governs one session, or None. A session's own entry wins; only the default
    session falls back to the shard's entry; a sibling worker never inherits it."""
    if session_key:
        own = get(override_key(shard, session_key))
        if own is not None:
            return own
        return get(shard) if default_session else None
    return get(shard)


def _write(data: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_name(f".{PATH.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, PATH)


def save(key: str, enabled: bool, millions=None) -> dict:
    """Store one override. `millions` only counts with enabled=True; ValueError if out of range."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a bool")
    m = None
    if millions is not None:
        m = validate_millions(millions)
        if not enabled:
            m = None
    entry = {"enabled": enabled, "millions": m, "ts": datetime.now(timezone.utc).isoformat()}
    data = load_all()
    data[key] = entry
    _write(data)
    return entry


def clear(key: str) -> bool:
    """Delete one entry; True if there was one."""
    data = load_all()
    if key not in data:
        return False
    del data[key]
    _write(data)
    return True
