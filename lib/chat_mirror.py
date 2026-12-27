#!/usr/bin/env python3
"""Shared Discord <-> dashboard chat mirror helpers (stdlib only).

Owns:
- Schema DDL for `channel_messages` and `webhook_sends` in agent-server.db.
- Mode-0600 webhook store (`data/discord-webhooks.json`) keyed by channel_id.
  Webhook URLs are secrets: never logged and never returned to the browser.
- Echo recognition by webhook id so a message typed in the dashboard is
  answered exactly once, even when Discord delivers the echo before the send
  call returns or after a restart.
- Strict Discord CDN host check for proxied attachment downloads.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# Default relative path inside WORKSPACE_ROOT.
WEBHOOK_STORE_REL = Path("data") / "discord-webhooks.json"

ALLOWED_CDN_HOSTS: frozenset[str] = frozenset({
    "cdn.discordapp.com",
    "media.discordapp.net",
})

CHANNEL_MESSAGES_DDL = """
CREATE TABLE IF NOT EXISTS channel_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE NOT NULL,
    channel_id TEXT NOT NULL,
    channel_name TEXT NOT NULL,
    agent TEXT,
    author TEXT NOT NULL,
    author_id TEXT DEFAULT '0',
    is_bot INTEGER DEFAULT 0,
    webhook_id TEXT,
    content TEXT NOT NULL DEFAULT '',
    reply_to_id TEXT,
    reply_to_author TEXT,
    reply_to_preview TEXT,
    attachments TEXT,
    reactions TEXT,
    source TEXT NOT NULL DEFAULT 'discord',
    status TEXT NOT NULL DEFAULT 'sent',
    edited_at TEXT,
    deleted INTEGER DEFAULT 0,
    is_dm INTEGER DEFAULT 0,
    is_private INTEGER DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

CHANNEL_MESSAGES_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_chan_msg_chan_ts ON channel_messages(channel_id, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_chan_msg_name_ts ON channel_messages(channel_name, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_chan_msg_agent_ts ON channel_messages(agent, created_at, id)",
)

WEBHOOK_SENDS_DDL = """
CREATE TABLE IF NOT EXISTS webhook_sends (
    queue_message_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    webhook_id TEXT,
    discord_message_id TEXT,
    content_sha TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'webhook',
    status TEXT NOT NULL DEFAULT 'in_flight',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
)
"""

WEBHOOK_MISSING_PERM_MSG = (
    "Posting under the bot name because it lacks Manage Webhooks. "
    "Add Manage Webhooks in Discord server settings (or re-invite the bot) "
    "so your messages post under your name."
)


def content_sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()


def safe_allowed_mentions() -> Dict[str, Any]:
    """No mention in a mirrored dashboard message may reach @everyone or a role."""
    return {"parse": []}


def fallback_text(author_name: str, content: str) -> str:
    """When Manage Webhooks is unavailable, prefix the owner's name."""
    name = (author_name or "Owner").strip().replace("\n", " ")[:60]
    body = content or ""
    if not body:
        return f"**{name}:**"
    return f"**{name}:** {body}"


def is_allowed_discord_cdn_url(url: str) -> bool:
    """Accept only HTTPS URLs on Discord's attachment CDN hosts."""
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_CDN_HOSTS:
        return False
    if parsed.username or parsed.password:
        return False
    return True


def is_own_webhook(webhook_id: Any, own_ids: Iterable[str]) -> bool:
    """Return True iff `webhook_id` matches one of this install's own webhooks.

    Any other webhook_id returns False and continues to be treated as a bot.
    """
    if webhook_id is None:
        return False
    wid = str(webhook_id).strip()
    if not wid or wid == "0":
        return False
    return wid in {str(x).strip() for x in own_ids if x}


def normalize_attachment(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Keep attachment metadata without exposing arbitrary host URLs."""
    url = str(raw.get("url") or "")
    out: Dict[str, Any] = {
        "filename": str(raw.get("filename") or "file")[:180],
        "size": int(raw.get("size") or 0),
        "content_type": str(raw.get("content_type") or "application/octet-stream")[:120],
    }
    att_id = raw.get("id") or raw.get("discord_attachment_id")
    if att_id is not None and str(att_id).strip():
        out["id"] = str(att_id).strip()
    local_path = raw.get("local_path")
    if isinstance(local_path, str) and local_path:
        out["local_path"] = local_path
    if url.startswith("/api/chat/") or is_allowed_discord_cdn_url(url):
        out["url"] = url
    return out


def parse_reactions_json(raw: Optional[str]) -> List[Dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        emoji = str(item.get("emoji") or "").strip()
        count = int(item.get("count") or 0)
        if emoji and count > 0:
            out.append({"emoji": emoji, "count": count})
    return out


def apply_reaction_delta(
    current: List[Dict[str, Any]],
    emoji: str,
    delta: int,
) -> List[Dict[str, Any]]:
    """Add or subtract 1 from a reaction list, dropping zero-count entries."""
    emoji = (emoji or "").strip()
    if not emoji or delta == 0:
        return list(current)
    out: List[Dict[str, Any]] = []
    found = False
    for item in current:
        if item.get("emoji") == emoji:
            found = True
            nxt = int(item.get("count") or 0) + delta
            if nxt > 0:
                out.append({"emoji": emoji, "count": nxt})
        else:
            out.append({"emoji": item["emoji"], "count": int(item.get("count") or 0)})
    if not found and delta > 0:
        out.append({"emoji": emoji, "count": delta})
    return out


def webhook_store_path(workspace_root: Path | str) -> Path:
    return Path(workspace_root) / WEBHOOK_STORE_REL


class WebhookStore:
    """Mode-0600 JSON file mapping channel_id -> {id, url, name}.

    Webhook URLs never leave this class through logs or public API helpers;
    callers that only need echo detection use `own_ids()`.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._mtime_ns: Optional[int] = None
        self._cache: Dict[str, Dict[str, str]] = {}

    def _load(self, force: bool = False) -> Dict[str, Dict[str, str]]:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self._mtime_ns = None
            self._cache = {}
            return self._cache
        if not force and self._mtime_ns == st.st_mtime_ns:
            return self._cache
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._cache
        parsed: Dict[str, Dict[str, str]] = {}
        if isinstance(raw, dict):
            for cid, rec in raw.items():
                if not isinstance(rec, dict):
                    continue
                wid = str(rec.get("id") or "").strip()
                url = str(rec.get("url") or "").strip()
                if wid and url:
                    parsed[str(cid)] = {
                        "id": wid,
                        "url": url,
                        "name": str(rec.get("name") or "Karakos Dashboard"),
                    }
        self._mtime_ns = st.st_mtime_ns
        self._cache = parsed
        return self._cache

    def _save(self, data: Dict[str, Dict[str, str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        fd, tmp_name = tempfile.mkstemp(
            prefix=".discord-webhooks-",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
            os.chmod(self.path, 0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self._load(force=True)

    def get(self, channel_id: str) -> Optional[Dict[str, str]]:
        return self._load().get(str(channel_id))

    def get_id(self, channel_id: str) -> Optional[str]:
        rec = self.get(channel_id)
        return rec["id"] if rec else None

    def set(self, channel_id: str, webhook_id: str, url: str, name: str = "Karakos Dashboard") -> None:
        data = dict(self._load(force=True))
        data[str(channel_id)] = {
            "id": str(webhook_id).strip(),
            "url": str(url).strip(),
            "name": str(name or "Karakos Dashboard"),
        }
        self._save(data)

    def delete(self, channel_id: str) -> None:
        data = dict(self._load(force=True))
        if str(channel_id) in data:
            del data[str(channel_id)]
            self._save(data)

    def own_ids(self) -> Set[str]:
        return {rec["id"] for rec in self._load().values() if rec.get("id")}


def split_webhook_id_url(rec: Dict[str, Any]) -> Tuple[str, str]:
    """Extract (id, url) from a Discord webhook API response object."""
    wid = str(rec.get("id") or "").strip()
    token = str(rec.get("token") or "").strip()
    url = str(rec.get("url") or "").strip()
    if not url and wid and token:
        url = f"https://discord.com/api/v10/webhooks/{wid}/{token}"
    return wid, url
