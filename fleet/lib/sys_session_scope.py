"""Session scoping for the sys commands /clear, /model and /effort.

/clear, /model and /effort take the channel/session key of the channel and
session they are run in, so nobody has to pass it by hand (an optional modifier
param overrides it).

Before this, /clear wrote the agent-wide respawn file and /model + /effort flipped the
agent-wide override, so one command hit every session of an agent. A session_workers
session (one per Discord channel, data/shards.json) is hosted by its own karakos-host
process under the key `<agent>__<channel id>`; this module is the one place that
decides which session a command targets and how its state is named.

Pure functions only: no Discord, no ssh, no filesystem writes. The adapter
(lib/herald/discord_adapter.py) and karakos-host (projects/pty-supervisor/karakos_host.py)
both call the naming helpers here, so the two cannot drift apart.
"""
from __future__ import annotations

import copy
import json
import os
import pathlib
import re
from typing import Optional

# Must equal projects/pty-supervisor/osgiliath.WORKER_SEP (test_sys_session_scope pins it).
WORKER_SEP = "__"
# Must match how the host spells the agent-scoped override key. The file stays the same
# (agent-model-override.json / agent-effort-override.json); only the key string differs.
OVERRIDE_SEP = "::"
MODIFIER_PREFIX = "session:"
PRIMARY_WORDS = ("primary", "main")
PRIMARY_LABEL = "primary"
# Auto-onboarded federated channels (the registry module below) run as amos-crab session_workers
# that data/shards.json does not list. Their identity map lives here, under the workspace.
ONBOARDED_SHARD = "amos-crab"
ONBOARDED_REGISTRY = pathlib.PurePosixPath("state/crab-cavern-onboarded-channels.json")


class SessionScopeError(ValueError):
    """A `session:<value>` modifier that names no session of the target agent. The message is user-facing."""


def host_key(shard: str, session_key: Optional[str] = None) -> str:
    """The karakos-host key of one session: the shard, or shard + session key for a session_workers worker."""
    return shard if not session_key else f"{shard}{WORKER_SEP}{session_key}"


def respawn_request_name(shard: str, session_key: Optional[str] = None) -> str:
    """state/<name> — the file /clear writes for one session. "amos" keeps the legacy name."""
    key = host_key(shard, session_key)
    return "amos-respawn-request" if key == "amos" else f"{key}-respawn-request"


def override_key(agent: str, session_key: Optional[str] = None) -> str:
    """The key a /model or /effort override is stored under: the agent, or `<agent>::<session key>`."""
    return agent if not session_key else f"{agent}{OVERRIDE_SEP}{session_key}"


def split_modifier(args: str) -> tuple[str, Optional[str]]:
    """Pull one `session:<value>` token out of a command's free-text args.

    Returns (remaining args, value or None). The token may sit anywhere. A bare
    `session:` with no value is an error, not a silent fall-through to the default.
    """
    keep: list[str] = []
    value: Optional[str] = None
    for tok in (args or "").split():
        if tok.lower().startswith(MODIFIER_PREFIX):
            if value is not None:
                raise SessionScopeError("Give at most one `session:<value>`.")
            value = tok[len(MODIFIER_PREFIX):].strip()
            if not value:
                raise SessionScopeError("`session:` needs a value: a channel id, a session name, or `primary`.")
            continue
        keep.append(tok)
    return " ".join(keep), value


def label_for(agent: str, session_key: str, worker: dict) -> str:
    """Human name of a worker session: the part of its tmux name between `<agent>__` and `-pty`
    (`amos__game-demo-pty` -> `game-demo`), else the channel key itself."""
    tmux = str((worker or {}).get("tmux") or "")
    prefix = f"{agent}{WORKER_SEP}"
    if tmux.startswith(prefix) and tmux.endswith("-pty") and len(tmux) > len(prefix) + len("-pty"):
        return tmux[len(prefix):-len("-pty")]
    return str(session_key)


def session_workers(agent: str, shards: dict) -> dict:
    """{channel key: label} for the agent's session_workers. `_comment` and non-dict entries are skipped."""
    spec = (shards or {}).get(agent) or {}
    out: dict = {}
    for key, worker in (spec.get("session_workers") or {}).items():
        if str(key).startswith("_") or not isinstance(worker, dict):
            continue
        out[str(key)] = label_for(agent, str(key), worker)
    return out


def _onboarded_label(channel_id: str, names: dict) -> str:
    """The session label of an onboarded channel: its terminal_only_channels name before any ' (', lowercased,
    non-alphanumerics -> '-', stripped; the bare channel id when that list does not name it."""
    base = str(names.get(channel_id) or "").split(" (", 1)[0].lower()
    return re.sub(r"[^a-z0-9]+", "-", base).strip("-") or channel_id


def with_onboarded_workers(shards: dict, workspace=None) -> dict:
    """Return a copy of `shards` where amos-crab's session_workers also holds every auto-onboarded
    federated channel in state/crab-cavern-onboarded-channels.json that data/shards.json does not list,
    each as {"tmux": "amos-crab__<label>-pty", "transport": "stream"}. <label> is the channel's
    terminal_only_channels name (text before any ' (', lowercased, non-alphanumerics -> '-', stripped) when
    that list has the id, else the id itself. Never overrides an existing session_workers entry. Missing or
    corrupt file -> returns `shards` unchanged (fail open). Only the shard 'amos-crab' is touched.
    """
    root = pathlib.Path(workspace) if workspace else pathlib.Path(os.path.abspath(__file__)).parent.parent
    try:
        onboarded = json.loads((root / ONBOARDED_REGISTRY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return shards
    if not isinstance(onboarded, dict) or not isinstance(shards, dict):
        return shards
    if not isinstance(shards.get(ONBOARDED_SHARD), dict):
        return shards
    names: dict = {}
    try:
        terminal = json.loads((root / "data" / "shards.json").read_text(encoding="utf-8")).get("terminal_only_channels") or []
        names = {str(c["id"]): str(c.get("name") or "") for c in terminal if isinstance(c, dict) and "id" in c}
    except (OSError, ValueError, AttributeError):
        names = {}
    merged = copy.deepcopy(shards)
    spec = merged[ONBOARDED_SHARD]
    workers = spec.get("session_workers")
    if not isinstance(workers, dict):
        workers = {}
    for ch in onboarded:
        key = str(ch)
        if key.startswith("_") or key in workers:
            continue
        label = _onboarded_label(key, names)
        workers[key] = {"tmux": f"{ONBOARDED_SHARD}{WORKER_SEP}{label}-pty", "transport": "stream"}
    spec["session_workers"] = workers
    return merged


def resolve_session(agent: str, channel_id, modifier: Optional[str], shards: dict) -> tuple[Optional[str], str]:
    """Which session a sys command targets. Returns (session_key or None for the primary, label).

    - No modifier: the channel the command was typed in, if it is one of the agent's
      session_workers channels; otherwise the primary (None), exactly as before.
    - `session:primary` / `session:main`: the primary, even from a worker channel.
    - `session:<value>`: a worker by channel id or by its tmux-name stem. Anything else
      raises SessionScopeError, which lists the sessions that do exist.
    """
    workers = session_workers(agent, shards)
    if modifier is None:
        ch = "" if channel_id is None else str(channel_id)
        if ch in workers:
            return ch, workers[ch]
        return None, PRIMARY_LABEL
    value = modifier.strip()
    if value.lower() in PRIMARY_WORDS:
        return None, PRIMARY_LABEL
    if value in workers:
        return value, workers[value]
    for key, label in workers.items():
        if label.lower() == value.lower():
            return key, label
    names = ", ".join([PRIMARY_LABEL] + list(workers.values()))
    raise SessionScopeError(f'No session "{value}" on {agent}. Sessions: {names}.')


def fresh_wake_argv(workspace: str, shard: str, session_key: str) -> list[str]:
    """argv that sets `fresh_next_wake` in one worker's session state (lib/session_state.py), the same
    flag karakos_host._take_fresh_next_wake consumes at the next spawn. Run it on the host that runs the worker."""
    code = ("import sys, pathlib; sys.path.insert(0, sys.argv[1]); import session_state; "
            "session_state.save_session_state(sys.argv[2], sys.argv[3], "
            "workspace=pathlib.Path(sys.argv[4]), extra={'fresh_next_wake': True})")
    return ["python3", "-I", "-c", code, f"{workspace}/lib", shard, session_key, workspace]


def control_row_channel(scope_key: Optional[str], channel_id, workers: dict) -> str:
    """The `channel_id` a control row (__MODEL_SET__ / __EFFORT_SET__) is queued under, which decides the
    bucket that claims it (queue_backend.claim_oldest matches channel_id; karakos-host claims with its own
    session key, and the primary claims with exclude_channel_ids = the worker channels).

    - A worker target: the worker's own key, so only that worker claims the row.
    - The primary target: the typed-in channel when it is not a worker channel (today's behaviour), else
      "0", which no worker claims, so the primary does.
    """
    if scope_key:
        return str(scope_key)
    ch = "" if channel_id is None else str(channel_id)
    if ch in (workers or {}):
        return "0"
    return ch
