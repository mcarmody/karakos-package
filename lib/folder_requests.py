"""Requests of an agent for a folder of the owner's computer (stdlib only).

The part inside the virtual machine. An agent asks, the owner answers in the
app outside the machine, and only that app can mount a folder. Nothing here
gives access: the worst a wrong row can do is change what a card says.

This module holds the file the app writes (read only, never written here), the
store (`folder_requests`, `folder_stops` and `folder_settings` in the agent
server's database),
the words of the Discord card and of the message that wakes the agent, and the
worker that sends the card. Every store function takes a `sqlite3.Connection`
and commits or rolls back by itself; each change and its check are one
statement, so two answers at the same time give one result.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

try:
    from . import redact, turn_card
except ImportError:
    import redact  # type: ignore[no-redef]
    import turn_card  # type: ignore[no-redef]

REQUEST_TTL_S = 24 * 3600
REFUSAL_HOLD_S = 7 * 24 * 3600
MAX_PENDING = 3
MAX_PENDING_PER_AGENT = 1
MAX_REASON_CHARS = 300
MAX_NAME_CHARS = 80
MAX_REQUESTS_JSON_BYTES = 32 * 1024
MAX_SHARED_FILE_BYTES = 256 * 1024
APPROVE_ADDRESS = "approve_address"     # the key in folder_settings
# "https://host" or "https://host:port", as the app writes it.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ADDRESS_RE = re.compile(rf"https://((?:{_LABEL}\.)*{_LABEL})(?::([1-9][0-9]{{0,4}}))?")

LEVELS = ("look", "change")
PENDING = "pending"
FINAL_STATES = ("allowed", "refused", "expired", "failed", "withdrawn")
SETTLE_STATES = ("allowed", "refused", "failed")   # what the app may answer
WAKE_STATES = ("allowed", "refused", "expired", "failed")

NOT_SHARING = "This installation shares no folders of a computer."
ASKED = ("The owner answers in the Karakos app. You get a message when they do. "
         "Do not wait for it.")

DDL = (
    """
CREATE TABLE IF NOT EXISTS folder_requests (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    shard TEXT NOT NULL,
    channel TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    computer TEXT NOT NULL,
    folder TEXT,
    name_key TEXT NOT NULL,
    level TEXT NOT NULL,
    reason TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    settled_at REAL,
    message_id TEXT,
    card_shown TEXT,
    woken INTEGER NOT NULL DEFAULT 0,
    result_name TEXT,
    result_mount TEXT,
    result_level TEXT
)
""",
    "CREATE INDEX IF NOT EXISTS idx_folder_requests_state ON folder_requests(state)",
    """
CREATE TABLE IF NOT EXISTS folder_stops (
    id TEXT PRIMARY KEY,
    mount TEXT NOT NULL,
    created_at REAL NOT NULL,
    done_at REAL
)
""",
    """
CREATE TABLE IF NOT EXISTS folder_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
""",
)


class BadRequest(ValueError):
    """A value was refused. The message is one sentence for the caller."""


# =============================================================================
# Text that somebody else wrote
# =============================================================================

# Marks that change the direction of text.
_DIRECTION_MARKS = frozenset(
    [0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])
_BREAKS = "\t\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
_MOUNT_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,254}")


def clean_text(value: Any) -> str:
    """One line, without control characters or direction marks."""
    text = "".join(" " if c in _BREAKS else c for c in str(value))
    text = "".join(c for c in text
                   if unicodedata.category(c) not in ("Cc", "Cs")
                   and ord(c) not in _DIRECTION_MARKS)
    return " ".join(text.split())


def _visible(text: str) -> str:
    """`text` without characters that draw nothing."""
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_reason(value: Any) -> str:
    if not isinstance(value, str):
        raise BadRequest("The reason must be text.")
    text = clean_text(value)
    if not _visible(text) or len(text) > MAX_REASON_CHARS:
        raise BadRequest(f"The reason must have 1 to {MAX_REASON_CHARS} characters.")
    return _clip(redact.redact_text(text), MAX_REASON_CHARS)


def clean_name(value: Any) -> str:
    """A folder name, never a path."""
    if not isinstance(value, str):
        raise BadRequest("The folder name must be text.")
    text = clean_text(value)
    if not _visible(text) or len(text) > MAX_NAME_CHARS:
        raise BadRequest(f"The folder name must have 1 to {MAX_NAME_CHARS} characters.")
    folded = unicodedata.normalize("NFKC", text)
    if "/" in folded or "\\" in folded or _visible(folded) in (".", ".."):
        raise BadRequest("Give the name of the folder, not a path.")
    return _clip(redact.redact_text(text), MAX_NAME_CHARS)


def clean_result_name(value: Any) -> str:
    """The name of the folder that the owner gave. It is the computer's own name
    of a folder, which may be long or hold "\\", so it is made to fit and never
    refused: the request would otherwise not end."""
    if not isinstance(value, str):
        raise BadRequest("The folder name must be text.")
    text = clean_text(value.replace("/", " ").replace("\\", " "))
    if not _visible(text):
        return "the folder"
    return _clip(redact.redact_text(text), MAX_NAME_CHARS)


def match_text(name: str) -> str:
    """The form of a name that two spellings share: case, spaces at the ends and
    invisible characters do not tell folders apart."""
    return _visible(unicodedata.normalize("NFKC", clean_text(name))).casefold()


def name_key(raw: Optional[str]) -> str:
    """What 'the same folder name' means. Taken from the name before secrets are
    masked (hashed, so no secret is stored); no name is a name of its own."""
    if raw is None:
        return ""
    return hashlib.sha256(match_text(raw).encode("utf-8")).hexdigest()


# =============================================================================
# The file the app writes
# =============================================================================

def shared_file(workspace: Any) -> Path:
    return Path(workspace) / "data" / "shared-folders.json"


def read_shared(workspace: Any) -> Optional[Dict[str, Any]]:
    """`data/shared-folders.json`, read fresh. None when it is missing or damaged:
    this installation then shares no folders. Never writes."""
    path = shared_file(workspace)
    try:
        if path.stat().st_size > MAX_SHARED_FILE_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["kind"] != "vm" or not isinstance(data["computer"], str) \
                or not isinstance(data["folders"], list):
            return None
        folders = []
        for entry in data["folders"]:
            values = [entry[k] for k in ("name", "mount", "level", "under", "since")]
            if not all(isinstance(v, str) for v in values):
                return None
            name, mount, level, under, since = values
            if level not in LEVELS or not _MOUNT_RE.fullmatch(mount):
                return None
            folders.append({"name": _clip(clean_text(name), 200), "mount": mount,
                            "level": level, "under": _clip(clean_text(under), 200),
                            "since": _clip(clean_text(since), 40)})
        computer = _clip(clean_text(data["computer"]), MAX_NAME_CHARS)
        return {"computer": computer or "the computer", "folders": folders}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def mount_path(mount: str) -> str:
    return os.path.expanduser(f"~/shared/{mount}")


def shared_already(shared: Dict[str, Any], folder: str, level: str) -> Optional[Dict[str, Any]]:
    """The shared folder of that name (or mount) with enough access, else None."""
    want = match_text(folder)
    for key in ("name", "mount"):
        for entry in shared["folders"]:
            if match_text(entry[key]) == want and (level == "look" or entry["level"] == "change"):
                return entry
    return None


# =============================================================================
# The store
# =============================================================================

def ensure_schema(conn: sqlite3.Connection) -> None:
    for statement in DDL:
        conn.execute(statement)
    conn.commit()


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in cur.execute(sql, params).fetchall()]
    finally:
        cur.close()


def _write(conn: sqlite3.Connection, sql: str, params: tuple) -> int:
    """One statement in its own transaction. Returns the rows changed."""
    with conn:
        return conn.execute(sql, params).rowcount


def expire(conn: sqlite3.Connection, now: float) -> int:
    """End every request that is 24 hours old. Called before anything reads."""
    return _write(
        conn, "UPDATE folder_requests SET state = 'expired', settled_at = expires_at"
              " WHERE state = 'pending' AND expires_at <= ?", (now,))


def get(conn: sqlite3.Connection, request_id: str, now: float) -> Optional[Dict[str, Any]]:
    """The request, with the address that its card may link to."""
    expire(conn, now)
    rows = _rows(conn, "SELECT r.*, (SELECT value FROM folder_settings WHERE key = ?)"
                       " AS approve_address FROM folder_requests r WHERE id = ?",
                 (APPROVE_ADDRESS, request_id))
    return rows[0] if rows else None


def pending(conn: sqlite3.Connection, now: float) -> List[Dict[str, Any]]:
    expire(conn, now)
    return _rows(conn, "SELECT * FROM folder_requests WHERE state = 'pending'"
                       " ORDER BY created_at, id")


def create(conn: sqlite3.Connection, *, agent: str, shard: str, channel: str,
           channel_id: str, computer: str, reason: Any, level: Any, folder: Any,
           owner_turn: bool, now: float) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Ask for a folder. `owner_turn` is what the server read from the running
    turn, never an argument of the agent.

    Returns ("created"|"existing", row), or ("refused_recently"|"agent_busy"|
    "too_many", None). Raises BadRequest for a value that is not acceptable."""
    if level not in LEVELS:
        raise BadRequest('The level must be "look" or "change".')
    text = clean_reason(reason)
    name = None if folder is None else clean_name(folder)
    key = name_key(folder)
    expire(conn, now)

    def same() -> Optional[Dict[str, Any]]:
        rows = _rows(conn, "SELECT * FROM folder_requests WHERE state = 'pending'"
                           " AND agent = ? AND name_key = ? AND level = ?", (agent, key, level))
        return rows[0] if rows else None

    found = same()
    if found:
        return "existing", found
    held_since = now - REFUSAL_HOLD_S
    request_id = uuid.uuid4().hex[:10]
    added = _write(
        conn,
        "INSERT INTO folder_requests (id, agent, shard, channel, channel_id, computer,"
        " folder, name_key, level, reason, state, created_at, expires_at)"
        " SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?"
        " WHERE (SELECT COUNT(*) FROM folder_requests WHERE state = 'pending') < ?"
        " AND (SELECT COUNT(*) FROM folder_requests WHERE state = 'pending' AND agent = ?) < ?"
        " AND (? OR NOT EXISTS (SELECT 1 FROM folder_requests WHERE state = 'refused'"
        "      AND name_key = ? AND settled_at > ?))",
        (request_id, agent, shard, channel, channel_id, computer, name, key, level, text,
         now, now + REQUEST_TTL_S,
         MAX_PENDING, agent, MAX_PENDING_PER_AGENT, int(owner_turn), key, held_since))
    if added:
        return "created", get(conn, request_id, now)
    if not owner_turn and _rows(
            conn, "SELECT 1 FROM folder_requests WHERE state = 'refused'"
                  " AND name_key = ? AND settled_at > ?", (key, held_since)):
        return "refused_recently", None
    mine = _rows(conn, "SELECT COUNT(*) AS n FROM folder_requests"
                       " WHERE state = 'pending' AND agent = ?", (agent,))[0]["n"]
    return ("agent_busy" if mine >= MAX_PENDING_PER_AGENT else "too_many"), None


def refusal_sentence(outcome: str) -> str:
    """Why `create` made no request, for the agent."""
    return {
        "refused_recently": ("The owner refused this folder in the last 7 days. Do not ask "
                             "for it again unless the owner brings it up."),
        "agent_busy": "You have a request that waits for an answer. Wait for it.",
        "too_many": "Too many folder requests wait for an answer. Ask again later.",
    }[outcome]


def settle(conn: sqlite3.Connection, request_id: str, state: str, now: float, *,
           name: Any = None, mount: Any = None, level: Any = None) -> str:
    """Give a pending request its final state: "ok", "unknown" or "finished".
    A final state never changes."""
    if state not in FINAL_STATES:
        raise BadRequest("That is not a final state.")
    result_name = result_mount = result_level = None
    if state == "allowed":
        result_name = clean_result_name(name)
        if not isinstance(mount, str) or not _MOUNT_RE.fullmatch(mount):
            raise BadRequest("The mount name is not acceptable.")
        if level not in LEVELS:
            raise BadRequest('The level must be "look" or "change".')
        result_mount, result_level = mount, level
    expire(conn, now)
    changed = _write(
        conn, "UPDATE folder_requests SET state = ?, settled_at = ?, result_name = ?,"
              " result_mount = ?, result_level = ? WHERE id = ? AND state = 'pending'"
              " AND expires_at > ?",
        (state, now, result_name, result_mount, result_level, request_id, now))
    if changed:
        return "ok"
    found = _rows(conn, "SELECT 1 FROM folder_requests WHERE id = ?", (request_id,))
    return "finished" if found else "unknown"


def unwoken(conn: sqlite3.Connection, now: float) -> List[Dict[str, Any]]:
    expire(conn, now)
    marks = ",".join("?" * len(WAKE_STATES))
    return _rows(conn, f"SELECT * FROM folder_requests WHERE woken = 0 AND state IN ({marks})"
                       " ORDER BY settled_at, id", WAKE_STATES)


def queue_wake(conn: sqlite3.Connection, row: Dict[str, Any], content: str) -> bool:
    """Queue the message that wakes the agent and mark the request, in one
    transaction: once, also after a restart. True when this call queued it."""
    with conn:
        if conn.execute("UPDATE folder_requests SET woken = 1 WHERE id = ? AND woken = 0",
                        (row["id"],)).rowcount != 1:
            return False
        conn.execute(
            "INSERT OR IGNORE INTO message_queue (agent, channel, channel_id, server, author,"
            " author_id, is_bot, content, message_id, mentions_agent)"
            " VALUES (?, ?, ?, 'local', 'folders', '0', 1, ?, ?, 1)",
            (row["shard"], row["channel"], row["channel_id"], content, f"folder-{row['id']}"))
    return True


def clean_address(value: Any) -> Optional[str]:
    """The address of the approval page, or None for none. Only "https://" with a
    host name of at most 253 characters, and a port: no path, user name, query or
    space, and no IP address."""
    if value is None:
        return None
    found = _ADDRESS_RE.fullmatch(value) if isinstance(value, str) else None
    if found is None or len(found[1]) > 253 or found[1].rsplit(".", 1)[-1].isdigit() \
            or int(found[2] or 443) > 65535:
        raise BadRequest("The address must be https:// and a host name, without a path.")
    return value


def set_address(conn: sqlite3.Connection, value: Any) -> None:
    """Keep the address, or remove it with None. The cards that wait are found by
    `cards_to_send` and edited."""
    address = clean_address(value)
    if address is None:
        _write(conn, "DELETE FROM folder_settings WHERE key = ?", (APPROVE_ADDRESS,))
    else:
        _write(conn, "INSERT OR REPLACE INTO folder_settings (key, value) VALUES (?, ?)",
               (APPROVE_ADDRESS, address))


def card_key(row: Dict[str, Any]) -> str:
    """What `card_shown` holds after this row's card was sent: the state, and for
    a waiting request the address of its link. Another key means an edit."""
    address = row.get("approve_address")
    if row["state"] == PENDING and address:
        return f"{PENDING} {address}"
    return row["state"]


def cards_to_send(conn: sqlite3.Connection, now: float) -> List[str]:
    """Requests whose card does not show their state or link yet. A request whose
    card was never posted gets one only while it is pending."""
    expire(conn, now)
    return [r["id"] for r in _rows(
        conn, "SELECT id FROM folder_requests WHERE channel_id != '0'"
              # The same as card_key(), in SQL.
              " AND (card_shown IS NULL OR card_shown != CASE WHEN state = 'pending'"
              "      THEN IFNULL('pending ' || (SELECT value FROM folder_settings WHERE key = ?),"
              "                  'pending')"
              "      ELSE state END)"
              " AND (message_id IS NOT NULL OR state = 'pending')"
              " AND IFNULL(card_shown, '') != 'gone'", (APPROVE_ADDRESS,))]


def set_card(conn: sqlite3.Connection, request_id: str, message_id: Optional[str],
             shown: Optional[str]) -> None:
    _write(conn, "UPDATE folder_requests SET message_id = ?, card_shown = ? WHERE id = ?",
           (message_id, shown, request_id))


def add_stop(conn: sqlite3.Connection, mount: str, now: float) -> str:
    """"Stop sharing" for one mount. One entry for each mount."""
    stop_id = uuid.uuid4().hex[:10]
    _write(conn, "INSERT INTO folder_stops (id, mount, created_at) SELECT ?, ?, ?"
                 " WHERE NOT EXISTS (SELECT 1 FROM folder_stops WHERE mount = ?)",
           (stop_id, mount, now, mount))
    return _rows(conn, "SELECT id FROM folder_stops WHERE mount = ?", (mount,))[0]["id"]


def finish_stop(conn: sqlite3.Connection, stop_id: str, now: float) -> bool:
    """The app took the stop over. False for an unknown or finished one."""
    return _write(conn, "UPDATE folder_stops SET done_at = ? WHERE id = ? AND done_at IS NULL",
                  (now, stop_id)) == 1


def stops(conn: sqlite3.Connection, shared: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every stop whose folder is still in the file. The others are removed, so
    that a folder shared again later is not stopped by an old press. A missing
    or damaged file removes nothing."""
    rows = _rows(conn, "SELECT * FROM folder_stops ORDER BY created_at, id")
    if shared is None:
        return rows
    mounts = {f["mount"] for f in shared["folders"]}
    for row in rows:
        if row["mount"] not in mounts:
            _write(conn, "DELETE FROM folder_stops WHERE id = ?", (row["id"],))
    return [r for r in rows if r["mount"] in mounts]


def iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def request_view(row: Dict[str, Any], agent_name: str) -> Dict[str, Any]:
    return {"id": row["id"], "agent": agent_name, "folder": row["folder"],
            "level": row["level"], "reason": row["reason"],
            "asked_at": iso(row["created_at"]), "expires_at": iso(row["expires_at"])}


def app_payload(requests: List[Dict[str, Any]], stop_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What `guest-folders.sh requests --json` prints: at most 32 kB."""
    payload = {"requests": list(requests),
               "stops": [{"id": s["id"], "mount": s["mount"]}
                         for s in stop_rows if s["done_at"] is None]}
    while len(json.dumps(payload).encode("utf-8")) > MAX_REQUESTS_JSON_BYTES:
        # What is left out now comes with the next call.
        (payload["stops"] or payload["requests"]).pop()
    return payload


# =============================================================================
# Words: the Discord card and the message to the agent
# =============================================================================

ACCENT_OFF = 0x6D6F78    # "off" in docs/design/round-two/discord.js
LINK_BUTTON = 5          # opens its address; Discord sends the bot nothing
_LEVEL_WORDS = {"look": "look only", "change": "look and change"}
ZWSP = turn_card.ZWSP


def _safe(value: Any, limit: Optional[int] = None) -> str:
    """turn_card.safe_text, and no address becomes a link on a permission card."""
    text = turn_card.safe_text(value, limit)
    return text.replace("://", ":" + ZWSP + "//").replace("www.", "www" + ZWSP + ".")


def render_card(row: Dict[str, Any], agent_name: str, owner_name: str) -> Dict[str, Any]:
    """The request's Components V2 message in its present state.

    A waiting card with an address has one link button to the approval page.
    Never a button that a press sends to the bot: a press on a Discord button
    must not approve (the machine handles those presses). The machine can lie
    about the link. That gives nothing: a passkey works only for its own host,
    and the page that the app serves shows the request itself."""
    state = row["state"]
    agent = _safe(agent_name, 60)
    owner = _safe(owner_name, 60)
    computer = _safe(row["computer"], MAX_NAME_CHARS)
    result = row["result_name"] if state == "allowed" else row["folder"]
    folder = _safe(result, MAX_NAME_CHARS * 2) if result else "A folder"
    when = f"<t:{int(row['settled_at'] or row['created_at'])}:f>"
    if state == PENDING:
        accent = turn_card.ACCENT_ASK
        level = _LEVEL_WORDS[row["level"]].capitalize()
        texts = [
            f"**{agent} asks for a folder**\n-# {folder}, on {computer}. {level}.",
            f"> {_safe(row['reason'])}",
            f"-# To answer, open Karakos on {computer}. The request ends in 24 hours.",
        ]
        link = _card_link(row)
        if link:
            texts[2] = "-# The request ends in 24 hours."
    else:
        accent = turn_card.ACCENT_OK if state == "allowed" else ACCENT_OFF
        heading, body = {
            "allowed": (f"{agent} has the folder",
                        f"{folder}, {_LEVEL_WORDS.get(row['result_level'] or '', 'look only')}. "
                        f"{owner} allowed it on {when}."),
            "refused": ("Folder refused", f"{folder}. {owner} refused it on {when}."),
            "expired": ("The folder request ended",
                        f"{folder}. Nobody answered in 24 hours. Ask {agent} again if you "
                        "still want this."),
            "failed": ("The folder was not added",
                       f"{folder}. The virtual machine runs without it."),
            "withdrawn": ("The folder request was withdrawn", f"{folder}. Nothing was shared."),
        }[state]
        texts = [f"**{heading}**\n-# {body}"]
    parts = [{"type": turn_card.COMP_TEXT_DISPLAY, "content": t} for t in texts]
    if state == PENDING and link:
        parts.insert(2, {"type": turn_card.COMP_ACTION_ROW, "components": [{
            "type": turn_card.COMP_BUTTON, "style": LINK_BUTTON,
            "label": "Answer with passkey", "url": link}]})
    return {
        "flags": turn_card.IS_COMPONENTS_V2,
        "allowed_mentions": {"parse": []},
        "components": [{
            "type": turn_card.COMP_CONTAINER,
            "accent_color": accent,
            "components": parts,
        }],
    }


def _card_link(row: Dict[str, Any]) -> Optional[str]:
    """The link of a waiting card. A name without a dot is left out: Discord may
    refuse such a link, and with it the whole card."""
    address = row.get("approve_address")
    if not address or "." not in address[len("https://"):].split(":")[0]:
        return None
    return address + "/"


def wake_text(row: Dict[str, Any]) -> str:
    """The one sentence the agent is woken with."""
    what = f'the folder "{row["folder"]}"' if row["folder"] else "a folder"
    if row["state"] == "allowed":
        return (f"Your folder request was allowed: the folder is at "
                f"{mount_path(row['result_mount'])} with "
                f"{_LEVEL_WORDS[row['result_level']]} access.")
    if row["state"] == "refused":
        return (f"The owner refused your request for {what}: do not ask for this folder again "
                "for 7 days unless the owner brings it up.")
    if row["state"] == "expired":
        return f"Your request for {what} ended: nobody answered in 24 hours."
    return (f"Your request for {what} did not work: the folder was not added, and the virtual "
            "machine runs without it.")


# =============================================================================
# The card worker
# =============================================================================

class CardSender:
    """Posts one card for each request and edits that message, with the retries
    of the turn card: 429 waits as Discord says, a 5xx or a lost connection gets
    the same further tries, 403 and 404 end it. What is not sent stays marked in
    the database and is tried again after a restart.

    `load(id)` gives the row now (or None), `save(id, message_id, shown)` records
    what Discord shows, `render(row)` gives the payload; `post` and `edit` are the
    turn card's two request functions, bound by the row."""

    def __init__(self, *, load: Callable[[str], Awaitable[Optional[Dict[str, Any]]]],
                 save: Callable[[str, Optional[str], Optional[str]], Awaitable[None]],
                 render: Callable[[Dict[str, Any]], Dict[str, Any]],
                 post: Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[tuple]],
                 edit: Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[tuple]],
                 log: Any = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._load, self._save, self._render = load, save, render
        self._post, self._edit = post, edit
        self._log, self._sleep = log, sleep
        self.tasks: Dict[str, asyncio.Task] = {}
        self._dirty: set = set()

    def kick(self, request_id: str) -> None:
        """The request may have changed. Never waits for Discord."""
        self._dirty.add(request_id)
        task = self.tasks.get(request_id)
        if task is None or task.done():
            self.tasks[request_id] = asyncio.get_running_loop().create_task(
                self._run(request_id))

    async def close(self) -> None:
        tasks = [t for t in self.tasks.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _warn(self, message: str) -> None:
        if self._log is not None:
            self._log.warning(message)

    async def _run(self, request_id: str) -> None:
        try:
            await self._send_until_current(request_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:     # a card must never take the server with it
            self._warn(f"folder card failed request={request_id}: {type(e).__name__}")

    async def _send_until_current(self, request_id: str) -> None:
        failures = 0
        unsure = False      # a failed post may still have made the message
        while True:
            self._dirty.discard(request_id)
            row = await self._load(request_id)
            if row is None or row["channel_id"] == "0" or row["card_shown"] == "gone":
                return
            posting = row["message_id"] is None
            if posting and row["state"] != PENDING and not unsure:
                return      # answered before anybody saw a card
            if not posting and row["card_shown"] == card_key(row):
                if request_id in self._dirty:
                    continue
                return
            message_id, retry_after = row["message_id"], None
            try:
                payload = self._render(row)
                if posting:
                    # A repeat of a post that did reach Discord returns that message.
                    payload = {**payload, "nonce": f"folder-{request_id}", "enforce_nonce": True}
                    message_id, status, retry_after = await self._post(row, payload)
                    if 200 <= status < 300 and not message_id:
                        status = 0
                else:
                    status, retry_after = await self._edit(row, payload)
            except Exception as e:
                self._warn(f"folder card request error request={request_id}: {type(e).__name__}")
                status = 0
            if 200 <= status < 300:
                # After an unsure post the message may hold older words: edit once.
                await self._save(request_id, str(message_id),
                                 None if posting and unsure else card_key(row))
                failures, unsure = 0, False
                continue
            self._warn(f"folder card {'post' if posting else 'edit'} failed "
                       f"request={request_id} status={status}")
            if status != 429 and not (status == 0 or status >= 500):
                # Gone, not ours to touch, or a payload Discord refuses.
                await self._save(request_id, row["message_id"], "gone")
                return
            if posting and status != 429:
                unsure = True
            if failures >= len(turn_card.FINAL_RETRY_DELAYS):
                self._warn(f"folder card not sent request={request_id}")
                return
            delay = turn_card.FINAL_RETRY_DELAYS[failures]
            if status == 429 and retry_after is not None:
                delay = min(turn_card.MAX_RETRY_AFTER_S, max(0.0, float(retry_after)))
            failures += 1
            await self._sleep(delay)
