#!/usr/bin/env python3
"""Shared Discord <-> dashboard chat mirror (stdlib only).

Owns:
- The `channel_messages` and `channel_message_ids` tables in agent-server.db.
  One row is one message on the page; `channel_message_ids` lists every Discord
  message that carries it (a long one is posted in parts), and edits, deletions,
  reactions and attachments find their row through it.
- The mode-0600 webhook store (`data/discord-webhooks.json`), keyed by channel
  id. A webhook address is a secret: never logged, never sent to the browser.
- Small pure helpers: webhook recognition, snowflake time, the CDN host check.

Every write is one statement through `msgqueue.write_commit`; an operation that
reads and then writes runs under `Mirror.lock()`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from . import msgqueue
except ImportError:
    import msgqueue  # type: ignore[no-redef]

# Default relative path inside WORKSPACE_ROOT.
WEBHOOK_STORE_REL = Path("data") / "discord-webhooks.json"
WEBHOOK_NAME = "Karakos Dashboard"

ALLOWED_CDN_HOSTS: frozenset[str] = frozenset({
    "cdn.discordapp.com",
    "media.discordapp.net",
})

DISCORD_EPOCH_MS = 1420070400000

CHANNEL_MESSAGES_DDL = """
CREATE TABLE IF NOT EXISTS channel_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE NOT NULL,
    channel_id TEXT NOT NULL,
    channel_name TEXT NOT NULL,
    thread_parent_id TEXT,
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
    fail_reason TEXT,
    edited_at TEXT,
    deleted INTEGER DEFAULT 0,
    is_dm INTEGER DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

CHANNEL_MESSAGE_IDS_DDL = """
CREATE TABLE IF NOT EXISTS channel_message_ids (
    discord_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    part_text TEXT,
    deleted INTEGER DEFAULT 0
)
"""

INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_chan_msg_chan_ts ON channel_messages(channel_id, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_chan_msg_ids_msg ON channel_message_ids(message_id)",
)

WEBHOOK_MISSING_PERM_MSG = (
    "Posting under the bot name because it lacks Manage Webhooks. "
    "Add Manage Webhooks in Discord server settings (or re-invite the bot) "
    "so your messages post under your name."
)

_FALLBACK_PREFIX_RE = re.compile(r"^\*\*[^*\n]{1,60}:\*\* ?")


def reply_row_id(queue_message_id: str) -> str:
    """The row id of an agent's answer to a queue row."""
    return f"{queue_message_id}#reply"


def safe_allowed_mentions() -> Dict[str, Any]:
    """No mention in a mirrored dashboard message may reach @everyone or a role."""
    return {"parse": []}


def fallback_text(author_name: str, content: str) -> str:
    """When Manage Webhooks is unavailable, prefix the owner's name."""
    name = (author_name or "Owner").strip().replace("\n", " ").replace("*", "")[:60]
    body = content or ""
    if not body:
        return f"**{name}:**"
    return f"**{name}:** {body}"


def webhook_username(name: str) -> str:
    """Discord refuses a webhook name that holds "discord" or "clyde"."""
    cleaned = re.sub(r"(?i)discord|clyde", "", (name or "").replace("\n", " ")).strip()
    return cleaned[:80] or "Owner"


def snowflake_time(discord_id: Any) -> Optional[float]:
    """Epoch seconds at which Discord made this id, or None if it is not one."""
    text = str(discord_id or "")
    if not text.isdigit() or len(text) < 15:
        return None
    return ((int(text) >> 22) + DISCORD_EPOCH_MS) / 1000.0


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


def _json_list(raw: Optional[str]) -> List[Any]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def parse_reactions_json(raw: Optional[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in _json_list(raw):
        if not isinstance(item, dict):
            continue
        emoji = str(item.get("emoji") or "").strip()
        count = int(item.get("count") or 0)
        if emoji and count > 0:
            out.append({"emoji": emoji, "count": count})
    return out


def apply_reaction_delta(current: List[Dict[str, Any]], emoji: str,
                         delta: int) -> List[Dict[str, Any]]:
    """Add `delta` to one emoji's count, dropping zero-count entries."""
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


class Mirror:
    """The two chat tables. `db` is the server's aiosqlite connection; every
    method is a no-op until `init` has run."""

    def __init__(self) -> None:
        self.db = None
        self._lock: Optional[asyncio.Lock] = None
        self._loop = None

    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._lock = loop, asyncio.Lock()
        return self._lock

    async def init(self, db) -> None:
        self.db = db
        for sql in (CHANNEL_MESSAGES_DDL, CHANNEL_MESSAGE_IDS_DDL):
            await msgqueue.write_commit(db, sql)
        have = {r[1] for r in await db.execute_fetchall("PRAGMA table_info(channel_messages)")}
        for column in ("thread_parent_id", "fail_reason"):
            if column not in have:
                await msgqueue.write_commit(
                    db, f"ALTER TABLE channel_messages ADD COLUMN {column} TEXT")
        for sql in INDEX_DDL:
            await msgqueue.write_commit(db, sql)

    async def _write(self, sql: str, params: Tuple = ()) -> int:
        _, count = await msgqueue.write_commit(self.db, sql, params)
        return count

    async def row(self, message_id: str) -> Optional[Dict[str, Any]]:
        if self.db is None:
            return None
        rows = await self.db.execute_fetchall(
            "SELECT * FROM channel_messages WHERE message_id = ?", (str(message_id),))
        return dict(rows[0]) if rows else None

    async def message_of(self, discord_id: str) -> Optional[str]:
        """The row a Discord message belongs to, or None."""
        if self.db is None:
            return None
        rows = await self.db.execute_fetchall(
            "SELECT message_id FROM channel_message_ids WHERE discord_id = ?", (str(discord_id),))
        return rows[0][0] if rows else None

    async def find(self, any_id: str) -> Optional[Dict[str, Any]]:
        """A row by one of its Discord ids, or by its own id."""
        return await self.row(await self.message_of(any_id) or any_id)

    async def parts(self, message_id: str) -> List[Dict[str, Any]]:
        """The Discord messages of a row, oldest first."""
        if self.db is None:
            return []
        rows = await self.db.execute_fetchall(
            "SELECT discord_id, part_text, deleted FROM channel_message_ids WHERE message_id = ? "
            "ORDER BY length(discord_id), discord_id", (str(message_id),))
        return [{"discord_id": r[0], "part_text": r[1], "deleted": bool(r[2])} for r in rows]

    async def insert(self, fields: Dict[str, Any]) -> bool:
        """INSERT OR IGNORE one row; True if it was new."""
        if self.db is None:
            return False
        clean = {k: v for k, v in fields.items() if v is not None}
        cols = ", ".join(clean)
        marks = ", ".join("?" * len(clean))
        return bool(await self._write(
            f"INSERT OR IGNORE INTO channel_messages ({cols}) VALUES ({marks})",
            tuple(clean.values())))

    async def map_id(self, discord_id: str, message_id: str, part_text: str) -> None:
        """Record that `discord_id` carries (a part of) row `message_id`."""
        if self.db is None:
            return
        async with self.lock():
            await self._map(str(discord_id), str(message_id), part_text)

    async def _map(self, discord_id: str, message_id: str, part_text: str) -> None:
        """A row made for this Discord message alone is folded into its owner."""
        if discord_id != message_id:
            stray = await self.row(discord_id)
            if stray is not None:
                await self._fold(stray, message_id)
        await self._write(
            "INSERT INTO channel_message_ids (discord_id, message_id, part_text) VALUES (?, ?, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET message_id = excluded.message_id",
            (discord_id, message_id, part_text))

    async def record(self, discord_id: str, fields: Dict[str, Any],
                     attachments: List[Dict[str, Any]], adopt=None) -> str:
        """A message seen in Discord: join the row it belongs to, or make one.
        `adopt()` names that row, (id, part text), for a post of our own that is
        not recorded yet. Returns the row's id."""
        if self.db is None:
            raise RuntimeError("chat history is not open")
        discord_id = str(discord_id)
        async with self.lock():
            owner = await self.message_of(discord_id)
            if owner is None and adopt is not None:
                claim = await adopt()
                if claim:
                    owner = claim[0]
                    await self._map(discord_id, owner, claim[1])
            if owner is None:
                owner = discord_id
                if await self.insert(fields):
                    await self._map(discord_id, discord_id, fields.get("content") or "")
                return owner
            await self._merge_attachments(owner, attachments)
            return owner

    async def _fold(self, stray: Dict[str, Any], message_id: str) -> None:
        target = await self.row(message_id)
        if target is None:
            return
        reactions = parse_reactions_json(target.get("reactions"))
        for item in parse_reactions_json(stray.get("reactions")):
            reactions = apply_reaction_delta(reactions, item["emoji"], item["count"])
        await self._write("UPDATE channel_messages SET reactions = ? WHERE message_id = ?",
                          (json.dumps(reactions) if reactions else None, message_id))
        await self._merge_attachments(message_id, _json_list(stray.get("attachments")))
        await self._write("DELETE FROM channel_messages WHERE message_id = ?", (stray["message_id"],))

    async def merge_attachments(self, message_id: str, attachments: List[Dict[str, Any]]) -> None:
        """Add Discord's attachment records to a row. A row typed in the
        dashboard already has its local files and is left alone."""
        if self.db is None or not attachments:
            return
        async with self.lock():
            await self._merge_attachments(message_id, attachments)

    async def _merge_attachments(self, message_id: str, attachments: List[Any]) -> None:
        row = await self.row(message_id)
        if row is None or row["source"] == "dashboard" or not attachments:
            return
        have = [a for a in _json_list(row.get("attachments")) if isinstance(a, dict)]
        seen = {a.get("id") for a in have}
        add = [a for a in attachments if isinstance(a, dict) and a.get("id") not in seen]
        if add:
            await self._write("UPDATE channel_messages SET attachments = ? WHERE message_id = ?",
                              (json.dumps(have + add), message_id))

    async def ensure_reply(self, fields: Dict[str, Any], *, append: bool = False) -> None:
        """The row of an agent's answer. A second post for the same queue row
        adds its text to it (`append`)."""
        if self.db is None:
            return
        async with self.lock():
            if await self.insert(fields) or not append:
                return
            row = await self.row(fields["message_id"])
            text = fields.get("content") or ""
            if row and text and text not in row["content"]:
                await self._write("UPDATE channel_messages SET content = ? WHERE message_id = ?",
                                  (f"{row['content']}\n{text}".strip(), fields["message_id"]))

    async def set_status(self, message_id: str, status: str, reason: Optional[str] = None) -> None:
        if self.db is None:
            return
        await self._write(
            "UPDATE channel_messages SET status = ?, fail_reason = ? WHERE message_id = ?",
            (status, (reason or "")[:200] or None, str(message_id)))

    async def edit(self, discord_id: str, content: str) -> bool:
        """Apply an edit of one Discord message. Only a change of its text counts."""
        if self.db is None:
            return False
        async with self.lock():
            row = await self.find(discord_id)
            if row is None or row["deleted"]:
                return False
            part = next((p for p in await self.parts(row["message_id"])
                         if p["discord_id"] == str(discord_id)), None)
            old = (part or {}).get("part_text")
            if old is None:
                old = row["content"]
            if (old or "").strip() == (content or "").strip():
                return False
            new = content
            if row["source"] == "dashboard" and not _FALLBACK_PREFIX_RE.match(old or ""):
                new = _FALLBACK_PREFIX_RE.sub("", content)   # posted under the bot's name
                if (old or "").strip() == new.strip():
                    return False
            text = row["content"]
            text = text.replace(old, new, 1) if old and old in text else new
            await self._write(
                "UPDATE channel_messages SET content = ?, edited_at = datetime('now') "
                "WHERE message_id = ?", (text, row["message_id"]))
            if part is not None:
                await self._write(
                    "UPDATE channel_message_ids SET part_text = ? WHERE discord_id = ?",
                    (new, str(discord_id)))
            return True

    async def delete(self, discord_id: str) -> bool:
        """Apply the deletion of one Discord message."""
        if self.db is None:
            return False
        async with self.lock():
            row = await self.find(discord_id)
            if row is None:
                return False
            await self._write("UPDATE channel_message_ids SET deleted = 1 WHERE discord_id = ?",
                              (str(discord_id),))
            parts = await self.parts(row["message_id"])
            if all(p["deleted"] for p in parts):
                await self._write(
                    "UPDATE channel_messages SET deleted = 1, content = '' WHERE message_id = ?",
                    (row["message_id"],))
                return True
            gone = next((p["part_text"] for p in parts if p["discord_id"] == str(discord_id)), "")
            if gone and gone in row["content"]:
                await self._write(
                    "UPDATE channel_messages SET content = ? WHERE message_id = ?",
                    (row["content"].replace(gone, "", 1).strip(), row["message_id"]))
            return True

    async def react(self, discord_id: str, emoji: str, delta: int) -> Optional[List[Dict[str, Any]]]:
        """Add or remove one reaction. Two at the same time both count."""
        if self.db is None:
            return None
        async with self.lock():
            row = await self.find(discord_id)
            if row is None:
                return None
            updated = apply_reaction_delta(
                parse_reactions_json(row["reactions"]), emoji, delta)
            await self._write("UPDATE channel_messages SET reactions = ? WHERE message_id = ?",
                              (json.dumps(updated), row["message_id"]))
            return updated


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
                        "name": str(rec.get("name") or WEBHOOK_NAME),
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

    def set(self, channel_id: str, webhook_id: str, url: str, name: str = WEBHOOK_NAME) -> None:
        data = dict(self._load(force=True))
        data[str(channel_id)] = {
            "id": str(webhook_id).strip(),
            "url": str(url).strip(),
            "name": str(name or WEBHOOK_NAME),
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
