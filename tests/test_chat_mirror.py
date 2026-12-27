"""Helpers of lib/chat_mirror.py, the outbox columns and the Discord permissions.
The flow through the server and relay is in tests/test_chat_flow.py."""
from __future__ import annotations

import asyncio
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import aiosqlite  # noqa: E402
import chat_mirror  # noqa: E402
import outbox as outbox_lib  # noqa: E402
from connectors import discord as discord_conn  # noqa: E402


def test_webhook_store_mode_0600_and_ids_only(tmp_path):
    store_path = tmp_path / "data" / "discord-webhooks.json"
    store = chat_mirror.WebhookStore(store_path)
    secret_url = "https://discord.com/api/v10/webhooks/123456/super-secret-token"
    store.set("999001", "123456", secret_url)

    assert store_path.exists()
    mode = stat.S_IMODE(os.stat(store_path).st_mode)
    assert mode == 0o600

    # Reloaded store (simulates process restart) sees the id and url.
    reloaded = chat_mirror.WebhookStore(store_path)
    assert reloaded.own_ids() == {"123456"}
    assert "super-secret-token" not in str(reloaded.own_ids())
    assert reloaded.get_id("999001") == "123456"


def test_own_webhook_is_recognised_after_a_restart(tmp_path):
    """Own webhook echo is recognised even before the send call returns or after restart.

    Any other webhook_id is NOT skipped and stays treated as a bot.
    """
    store_path = tmp_path / "discord-webhooks.json"
    store = chat_mirror.WebhookStore(store_path)
    store.set("111", "777001", "https://discord.com/api/v10/webhooks/777001/tok")

    # Early delivery: before send returns, webhook_id is already persisted.
    assert chat_mirror.is_own_webhook("777001", store.own_ids()) is True

    # After restart: a fresh WebhookStore instance reads the same file.
    after_restart = chat_mirror.WebhookStore(store_path)
    assert chat_mirror.is_own_webhook("777001", after_restart.own_ids()) is True

    # Different webhook: still treated as a bot (not skipped as own echo).
    assert chat_mirror.is_own_webhook("888002", after_restart.own_ids()) is False
    assert chat_mirror.is_own_webhook(None, after_restart.own_ids()) is False
    assert chat_mirror.is_own_webhook("0", after_restart.own_ids()) is False


def test_fallback_and_allowed_mentions():
    assert chat_mirror.fallback_text("Maya", "hello @everyone") == "**Maya:** hello @everyone"
    assert chat_mirror.safe_allowed_mentions() == {"parse": []}


def test_discord_cdn_host_validation():
    assert chat_mirror.is_allowed_discord_cdn_url(
        "https://cdn.discordapp.com/attachments/1/2/photo.png?ex=abc"
    )
    assert chat_mirror.is_allowed_discord_cdn_url(
        "https://media.discordapp.net/attachments/1/2/photo.png"
    )
    # Disallowed hosts, schemes, userinfo
    assert not chat_mirror.is_allowed_discord_cdn_url("https://evil.example.com/photo.png")
    assert not chat_mirror.is_allowed_discord_cdn_url("http://cdn.discordapp.com/attachments/1/2/a.png")
    assert not chat_mirror.is_allowed_discord_cdn_url("https://192.0.2.1/a.png")
    assert not chat_mirror.is_allowed_discord_cdn_url(
        "https://cdn.discordapp.com@evil.example.com/a.png"
    )
    assert not chat_mirror.is_allowed_discord_cdn_url("file:///etc/passwd")


def test_reactions_delta():
    rx = chat_mirror.apply_reaction_delta([], "👍", 1)
    assert rx == [{"emoji": "👍", "count": 1}]
    rx = chat_mirror.apply_reaction_delta(rx, "👍", 1)
    assert rx == [{"emoji": "👍", "count": 2}]
    rx = chat_mirror.apply_reaction_delta(rx, "👍", -1)
    assert rx == [{"emoji": "👍", "count": 1}]
    rx = chat_mirror.apply_reaction_delta(rx, "👍", -1)
    assert rx == []


def test_outbox_mirror_down_then_up_sends_once(tmp_path):
    """When Discord is down, enqueue a mirror row once; when up, mark delivered once."""
    db_path = tmp_path / "outbox.db"
    conn = outbox_lib.open_store(db_path)
    rid, claimed = outbox_lib.enqueue(
        conn,
        "main",
        "12345",
        "Plan dinners",
        queue_message_id="dash-1",
        allowed_mentions=chat_mirror.safe_allowed_mentions(),
        via_webhook={"mode": "webhook", "username": "Maya", "avatar_url": None},
        now=1000.0,
    )
    assert not claimed

    # Simulate Discord down -> record retry failure -> comes back up -> delivered.
    due = outbox_lib.claim_due(conn, now=1000.0)
    assert len(due) == 1
    assert due[0]["id"] == rid
    outbox_lib.record_failure(conn, rid, "retry", 503, "down", None, now=1001.0)

    # Not due immediately due to backoff; due later.
    later_due = outbox_lib.claim_due(conn, now=2000.0)
    assert len(later_due) == 1
    assert later_due[0]["id"] == rid
    outbox_lib.record_chunk(conn, rid, "9990001", now=2001.0)
    assert outbox_lib.mark_delivered(conn, rid, now=2001.0) is True

    # Never claimed a second time.
    assert outbox_lib.claim_due(conn, now=9999.0) == []
    conn.close()


def test_snowflake_time_and_webhook_name():
    made = (1_700_000_000_000 - chat_mirror.DISCORD_EPOCH_MS) << 22
    assert chat_mirror.snowflake_time(str(made)) == 1_700_000_000.0
    assert chat_mirror.snowflake_time("msg-1") is None
    assert chat_mirror.webhook_username("Clyde of Discord") == "of"
    assert chat_mirror.webhook_username("discord") == "Owner"


def test_manage_webhooks_in_discord_invite_permissions():
    assert "MANAGE_WEBHOOKS" in discord_conn.PERMISSIONS
    assert discord_conn.permission_bits() & (1 << 29)
    url = discord_conn.invite_url("123456789")
    assert f"permissions={discord_conn.permission_bits()}" in url


def test_a_row_made_for_an_echo_is_folded_into_its_owner(tmp_path):
    """An echo that nobody recognised gets a row; the send call's id takes it back."""
    async def scenario():
        async with aiosqlite.connect(tmp_path / "chat.db") as db:
            db.row_factory = aiosqlite.Row
            chat = chat_mirror.Mirror()
            await chat.init(db)
            base = {"channel_id": "5001", "channel_name": "general", "author": "Sam"}
            await chat.insert({**base, "message_id": "dash-1", "content": "hello",
                               "source": "dashboard"})
            await chat.record("9001", {**base, "message_id": "9001", "content": "hello"}, [])
            await chat.react("9001", "👍", 1)
            await chat.map_id("9001", "dash-1", "hello")
            rows = await db.execute_fetchall("SELECT message_id, reactions FROM channel_messages")
            assert [r["message_id"] for r in rows] == ["dash-1"]
            assert chat_mirror.parse_reactions_json(rows[0]["reactions"]) == \
                [{"emoji": "👍", "count": 1}]
    asyncio.run(scenario())
