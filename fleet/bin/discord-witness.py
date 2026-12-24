#!/usr/bin/env python3
"""discord-witness — an independent record of what Discord actually received.

Every duplicate-post investigation so far has read a sender's account of
itself: the supervisor's audit log, the pump's cursor, the hook's dedup file.
Four have ended "root cause unconfirmed", because a process that posts without
logging is invisible to all of them, and every process posting as the Amos bot
shares one identity, so the channel cannot tell them apart either.

This holds a gateway connection and writes down every message the bot creates,
with the `nonce` the sender stamped on it. It is a witness, not a participant:
it never posts, never dedups, never suppresses. Read-only by construction, so
it cannot become the thing that causes the next duplicate.

Attribution, once senders stamp nonces (tool_events._sender_nonce and
scripts/discord_post._sender_nonce):

    same content, two nonces  -> two senders; each nonce names a pid
    same content, one nonce   -> one sender posted twice below its own audit
                                 line, or Discord accepted one request as two
    same content, no nonce    -> a sender that predates the stamp; the pid in
                                 the surviving nonce still narrows it

Output: logs/discord-witness.jsonl, one object per message. Duplicates are
flagged inline (`dup_of`), so finding the next occurrence is a grep rather
than an investigation.

Duplicate rule (NIENNA N-2026-10-03-060): a message is a duplicate only if it
is byte-identical to our *immediately preceding* own message in the same
channel. Alternating state notices (pause / resume / pause ...) legitimately
repeat text, with a different post between each copy; matching against a
global window flagged every one. `dup_of` names the first message of the run.

Run:  nohup .venv/bin/python bin/discord-witness.py &
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import discord

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import household as _household  # noqa: E402
import paths as _paths  # noqa: E402
WORKSPACE = _paths.home()
OUT_PATH = _paths.logs() / "discord-witness.jsonl"
# Where a detected duplicate is announced. Recording it in the JSONL alone
# was not enough: the witness once logged dup_of correctly and
# nobody saw it until a person noticed the double post by eye.
try:
    SIGNALS_CHANNEL_ID = int(_household.channel_id("signals"))
except (KeyError, ValueError):
    SIGNALS_CHANNEL_ID = 0
ALERT_PREFIX = ":repeat: **Double post** — "

# Per-channel state: channel_id -> (digest, first message id of the current run
# of identical posts). Only the most recent own message per channel is needed;
# an intervening different post resets the run (see module docstring).


def classify_dup(state: dict, channel_id, digest: str, message_id,
                 repeatable: bool, has_content: bool) -> str | None:
    """Return the id (str) of the run's first message if this is a repost.

    Mutates `state`. Pure otherwise, so it is testable without discord.py.
    """
    # Exempt lines (gear, [SYS], #signals) never count as a post between two
    # copies: a double post with a gear line between them is still a double post.
    if repeatable:
        return None
    prev = state.get(channel_id)
    dup_of = None
    if prev is not None and prev[0] == digest and has_content:
        dup_of = str(prev[1])
    run_start = prev[1] if prev is not None and prev[0] == digest else message_id
    state[channel_id] = (digest, run_start)
    return dup_of


def _token() -> str | None:
    """The Amos bot token — the identity whose duplicates we are chasing."""
    for var in ("DISCORD_BOT_TOKEN_AMOS", "DISCORD_BOT_TOKEN", "DISCORD_TOKEN"):
        val = os.environ.get(var)
        if val:
            return val
    env = _paths.home() / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            for var in ("DISCORD_BOT_TOKEN_AMOS", "DISCORD_BOT_TOKEN"):
                if line.startswith(f"{var}="):
                    return line.split("=", 1)[1].strip().strip("'\"")
    return None


def message_fingerprint(content: str, embeds: list[dict] | None = None) -> str:
    """12-char sha1 identifying a message by content plus embed substance.

    Council summaries post content = a bare mention with the real text in an
    embed, so content alone made every one look like a repost of the last.
    With no embeds this is exactly the legacy content-only digest, keeping
    historical `sha1_12` rows comparable.
    """
    h = hashlib.sha1(content.encode())
    for emb in embeds or []:
        footer = emb.get("footer") or {}
        author = emb.get("author") or {}
        canon = {
            "title": emb.get("title"),
            "description": emb.get("description"),
            "url": emb.get("url"),
            "fields": [[f.get("name"), f.get("value")]
                       for f in (emb.get("fields") or [])],
            "footer": footer.get("text"),
            "author": author.get("name"),
        }
        h.update(b"\x00embed\x00")
        h.update(json.dumps(canon, sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()[:12]


class Witness(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        # Invisible: this is a second gateway session on the Amos bot token. Discord shows a bot's most
        # available status across sessions, so a default (online) witness pinned the Amos bot green and hid
        # herald-relay's busy presence.
        super().__init__(intents=intents, status=discord.Status.invisible)
        self.recent: dict[int, tuple[str, int]] = {}

    async def on_ready(self) -> None:
        print(f"discord-witness: watching as {self.user} (id {self.user.id})",
              flush=True)

    async def on_message(self, message: discord.Message) -> None:
        # Only the identity under investigation. Other bots and humans are
        # noise here and logging them would make the file useless as evidence.
        if self.user is None or message.author.id != self.user.id:
            return

        content = message.content or ""
        # Our own duplicate alerts are posted under this same identity; do
        # not record or re-flag them.
        if content.startswith(ALERT_PREFIX):
            return
        embeds = [e.to_dict() for e in message.embeds]
        digest = message_fingerprint(content, embeds)

        # Gear lines (`-# :gear: …`) are legitimately repeatable — two Edits to
        # the same file in one turn produce two byte-identical posts, and
        # flagging those buried the real finding under 50-odd false positives
        # on the first evening. Record them, never flag them.
        # Same for `[SYS]` control echoes (a /model flip is echoed in every
        # channel it touches) and for everything in #signals — machine status
        # that repeats by design (**File changes** summaries alone were 549 of
        # 563 dup_of rows on 2026-09-05). Only conversational channels can
        # double-post in the sense anyone cares about.
        repeatable = (
            content.startswith("-# ")
            or content.startswith("`[SYS]`")
            or message.channel.id == SIGNALS_CHANNEL_ID
        )

        dup_of = classify_dup(self.recent, message.channel.id, digest,
                              message.id, repeatable, bool(content or embeds))

        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "created_at": message.created_at.isoformat(),
            "message_id": str(message.id),
            "channel_id": str(message.channel.id),
            "nonce": message.nonce,
            "chars": len(content),
            "embeds": len(embeds),
            "sha1_12": digest,
            "head": content[:80],
            "dup_of": dup_of,
        }
        if dup_of:
            print(f"discord-witness: DUPLICATE {message.id} of {dup_of} "
                  f"nonce={message.nonce!r} chars={len(content)}", flush=True)
            try:
                ch = self.get_channel(SIGNALS_CHANNEL_ID)
                if ch is not None:
                    await ch.send(
                        f"{ALERT_PREFIX}<#{message.channel.id}> message "
                        f"{message.id} is a byte-identical repost of {dup_of} "
                        f"({len(content)} chars). "
                        f"`bin/discord-post-audit.py --since <ts>` for the send-site trace.",
                        suppress_embeds=True,
                    )
            except Exception as exc:  # never let alerting kill the witness
                print(f"discord-witness: alert failed: {exc}", file=sys.stderr,
                      flush=True)

        try:
            OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
            with OUT_PATH.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
        except Exception as exc:  # never let logging kill the witness
            print(f"discord-witness: write failed: {exc}", file=sys.stderr,
                  flush=True)


def main() -> int:
    token = _token()
    if not token:
        print("discord-witness: no Amos bot token found", file=sys.stderr)
        return 1
    Witness().run(token, log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
