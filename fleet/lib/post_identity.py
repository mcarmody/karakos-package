"""Which Discord bot account a post goes out under.

Build reports post as the Telchar bot, internal (non-build) comms post as
Herald, and the Amos bot is kept for
conversation. This module is the single resolver; callers that have a channel
id (and optionally a purpose or an explicit account) ask it and fall back to
their own default (the Amos token) when it returns None.

No tokens live here, only account names and public bot user ids. The ids and
aliases live in config/post-identity.json (paths.config()); the file is read at
import, KARAKOS_POST_IDENTITY_FILE overrides the path. A missing or unreadable
file gives neutral defaults (no internal channels, no bot ids, no aliases).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402


def _load_config() -> dict:
    override = os.environ.get("KARAKOS_POST_IDENTITY_FILE", "").strip()
    path = Path(override).expanduser() if override else _paths.config() / "post-identity.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


_CONFIG = _load_config()

# Machine-internal channels: nobody is conversing with Amos there. Channels people
# talk in, and everything in the shared external server, are deliberately absent.
INTERNAL_CHANNELS = frozenset(str(c) for c in (_CONFIG.get("internal_channels") or {}))

# Account name -> DISCORD_BOT_TOKEN_<SUFFIX>. An account's token may be stored
# under an older name.
ACCOUNT_ALIASES = {str(k): str(v) for k, v in (_CONFIG.get("account_aliases") or {}).items()}

# Bot user ids (public), for the inbound loop guard.
BOT_IDS = {str(k): str(v) for k, v in (_CONFIG.get("bot_ids") or {}).items()}

TELCHAR_ID = BOT_IDS.get("telchar", "")
HERALD_ID = BOT_IDS.get("herald", "")
HERALD_ID_INT = int(HERALD_ID) if HERALD_ID else 0


def is_internal(channel_id) -> bool:
    return str(channel_id) in INTERNAL_CHANNELS


def account_for(channel_id, purpose: str | None = None, explicit: str | None = None) -> str | None:
    """Account name to post under, or None for the caller's default (Amos).

    explicit wins; purpose "build" -> telchar; an internal channel -> herald.
    """
    if explicit:
        return explicit
    if purpose and str(purpose).strip().lower() == "build":
        return "telchar"
    if channel_id is not None and str(channel_id) in INTERNAL_CHANNELS:
        return "herald"
    return None


def token_env_keys(account: str) -> list[str]:
    """Env/.env key names to try for an account, most specific first."""
    suffix = ACCOUNT_ALIASES.get(account.lower(), account).upper()
    return [f"DISCORD_BOT_TOKEN_{suffix}"]


def load_token(account: str, env=None, env_file=None) -> str:
    """Token for an account from the environment, else the workspace .env.

    Empty string when neither has it; the caller keeps its default token.
    Never logs or returns anything but the value for the one account asked.
    """
    import os
    from pathlib import Path
    env = os.environ if env is None else env
    keys = token_env_keys(account)
    for key in keys:
        if env.get(key):
            return env[key]
    path = Path(env_file) if env_file else _paths.home() / ".env"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return ""
    for key in keys:
        for line in lines:
            line = line.strip()
            if line.startswith(f"{key}="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    return value
    return ""


def token_for_channel(channel_id, default_token: str, env=None, env_file=None) -> str:
    """Relay-side pick: the Herald token for an internal channel, else default_token
    (also the fallback when no Herald token is configured)."""
    if channel_id is not None and str(channel_id) in INTERNAL_CHANNELS:
        return load_token("herald", env=env, env_file=env_file) or default_token
    return default_token


def is_amos_shard(agent: str | None) -> bool:
    a = (agent or "").lower()
    return a == "amos" or a.startswith("amos-")


def inbound_drop_reason(author_id, channel_ids, target_agent: str | None = None) -> str | None:
    """Why an inbound message must not become an agent turn, or None.

    Loop guard for the post-identity split: the Telchar bot's messages (build
    reports) are never a turn for anyone; Herald's messages in an internal
    channel are never a turn for an Amos shard (Herald's own messages elsewhere,
    e.g. #bellboard, keep today's behaviour). channel_ids is the message's
    channel plus its parent, if it is a thread. target_agent=None skips the
    Herald check (the target is not known yet).
    """
    aid = str(author_id)
    if aid == TELCHAR_ID:
        return "telchar-authored (build-report bot, never a turn)"
    if aid == HERALD_ID and target_agent is not None and is_amos_shard(target_agent):
        if any(str(c) in INTERNAL_CHANNELS for c in channel_ids if c is not None):
            return "herald-authored in an internal channel (never a turn for an amos shard)"
    return None
