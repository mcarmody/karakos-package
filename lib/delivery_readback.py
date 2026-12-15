"""Delivery readback: did what the outbox calls `delivered` actually land?

`outbox_audit` catches rows that never left (dead, stuck). This catches the
other failure: a row marked `delivered` whose Discord message is not in the
channel. It reads `data/outbox/outbox.db` read-only, fetches a bounded window of
each channel's history and compares ids. It never sends, retries or edits.

A message missing from history may have been deleted by a person; the finding
says "missing or deleted". A channel that cannot be read (403, 404, 429,
network) is `unverified`, never `missing`.

The bot token is read from the environment variable named by `token_env`
(never argv) and is never logged or returned.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path

from findings import make

WINDOW_S = 86400
PAGE = 100
MAX_PAGES = 5          # per channel: bounds Discord requests on a big outbox
API = "https://discord.com/api/v10"


def read_claims(db, now, window_s=WINDOW_S):
    """{(agent, channel): [(outbox_id, message_id)]} for delivered rows in the window."""
    out = {}
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            rows = con.execute(
                "SELECT id, agent, channel_id, message_ids FROM outbox "
                "WHERE status='delivered' AND created_at >= ?", (now - window_s,)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    for oid, agent, ch, mids in rows:
        try:
            ids = [str(m) for m in json.loads(mids or "[]")]
        except ValueError:
            continue
        for m in ids:
            out.setdefault((agent, str(ch)), []).append((oid, m))
    return out


def discord_fetch(channel, after, token):
    """One page of message ids after `after`. Raises OSError on any failure."""
    req = urllib.request.Request(
        f"{API}/channels/{channel}/messages?limit={PAGE}&after={after}",
        headers={"Authorization": f"Bot {token}", "User-Agent": "karakos-readback"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return [str(m["id"]) for m in json.load(r)]
    except (urllib.error.URLError, ValueError, KeyError) as e:
        raise OSError(type(e).__name__) from None   # never carry headers or URL


def check(claims, fetch, token_for, max_pages=MAX_PAGES):
    """-> {"missing": [(channel, outbox_id, message_id)], "unverified": [channel]}.

    `fetch(channel, after, token) -> [ids]`; `token_for(agent) -> str|None`.
    Ids past the page cap are unverified, not missing."""
    missing, unverified = [], []
    for (agent, ch), items in claims.items():
        token = token_for(agent)
        if not token:
            unverified.append(ch)
            continue
        ids = sorted({int(m) for _, m in items})
        cursor, seen, horizon = ids[0] - 1, set(), ids[0] - 1
        try:
            for _ in range(max_pages):
                page = [int(x) for x in fetch(ch, cursor, token)]
                seen.update(page)
                if page:
                    horizon = max(horizon, max(page))
                if len(page) < PAGE:
                    horizon = ids[-1]
                    break
                cursor = max(page)
        except OSError:
            unverified.append(ch)
            continue
        for oid, m in items:
            if int(m) not in seen and int(m) <= horizon:
                missing.append((ch, oid, m))
    return {"missing": missing, "unverified": sorted(set(unverified))}


def audit(result, prev):
    """Findings, one per change in the missing set (like outbox_audit)."""
    prev = prev or {}
    keys = sorted(f"{c}:{m}" for c, _, m in result["missing"])
    out = []
    if keys and keys != prev.get("missing"):
        out.append(make("outbox-unlanded", "discord", "warn",
                        f"{len(keys)} message(s) the outbox marked delivered are missing "
                        f"from channel history (dropped, or deleted by a person)",
                        detail={"missing": keys[:20]}))
    return out


def prev_path(workspace):
    return Path(workspace) / "data" / "health" / "delivery-readback.json"


def load_prev(workspace):
    try:
        d = json.loads(prev_path(workspace).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def readback_stage(workspace, now, config, fetch=discord_fetch, token_for=None, clock=None):
    """Monitor stage; off unless config['delivery_readback'] is true."""
    if not config.get("delivery_readback"):
        return []
    from findings import atomic_write
    ws = Path(workspace)
    db = ws / "data" / "outbox" / "outbox.db"
    if not db.exists():
        return []
    token_for = token_for or (lambda agent: os.environ.get(
        config.get("readback_token_env") or "DISCORD_BOT_TOKEN_PRIMARY"))
    claims = read_claims(db, time.time() if clock is None else clock)
    result = check(claims, fetch, token_for)
    fs = audit(result, load_prev(ws))
    atomic_write(prev_path(ws), json.dumps(
        {"missing": sorted(f"{c}:{m}" for c, _, m in result["missing"])}))
    return fs
