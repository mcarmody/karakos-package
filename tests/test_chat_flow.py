"""The dashboard chat end to end: the real `handle_message`, outbox sender, chat
routes (bin/agent-server.py) and relay handlers (bin/relay.py) against a fake
Discord. Nothing is sent to Discord; the only socket is the agent server on
loopback.
"""
import asyncio
import importlib.util
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from aiohttp.test_utils import TestServer

PACKAGE_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PACKAGE_ROOT / "lib"))
discord = pytest.importorskip("discord", reason="relay.py imports discord.py")

API = "https://discord.com/api/v10"
GUILD, APP_ID, BOT_ID, OWNER_ID = 42, "9001", 111, 7007
GENERAL, SECRET, THREAD = "5001", "5002", "5003"
TOKEN = "server-token"
BOT_TOKEN = "bot-token-value"
HOOK_SECRET = "hook-secret-value"

AGENTS = {"version": 2, "agents": {
    "main": {"name": "Robin", "role": "primary"},
    "helper": {"name": "Wren", "role": "monitor"},
}}
CHANNELS = {
    "server_id": str(GUILD),
    "private_channels": [SECRET],
    "channels": {
        "secret": {"id": SECRET, "default_agent": "main"},
        "general": {"id": GENERAL, "default_agent": "main"},
    },
}


def _load(name, path, workspace):
    prev = os.environ.get("WORKSPACE_ROOT")
    os.environ["WORKSPACE_ROOT"] = str(workspace)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    finally:
        if prev is None:
            os.environ.pop("WORKSPACE_ROOT", None)
        else:
            os.environ["WORKSPACE_ROOT"] = prev
    return module


# --- fake Discord ------------------------------------------------------------

class Resp:
    def __init__(self, status, payload=None):
        self.status, self.payload, self.headers = status, payload, {}

    async def json(self):
        return self.payload

    async def text(self):
        return json.dumps(self.payload if self.payload is not None else {})


class Call:
    def __init__(self, run):
        self.run = run

    async def __aenter__(self):
        return await self.run()

    async def __aexit__(self, *exc):
        return False


class FakeDiscord:
    """One server's webhooks and messages. `script` holds the outcomes of the
    next message posts: "ok", "lost" (delivered, then no answer), "down" (no
    answer, not delivered) or a status code."""

    def __init__(self, clock):
        self.clock = clock
        self.requests = []      # (method, url, headers, body, had_timeout)
        self.script = []
        self.messages = []
        self.hooks = {}         # channel id -> [webhook]
        self.forbid_hooks = False
        self.gateway = None     # async callback(message), during the post
        self.n = 0

    def snowflake(self):
        self.n += 1
        return str(((int(self.clock() * 1000) - 1420070400000) << 22) + self.n)

    def get(self, url, **kw):
        return self._call("GET", url, kw)

    def post(self, url, **kw):
        return self._call("POST", url, kw)

    def put(self, url, **kw):
        return self._call("PUT", url, kw)

    def patch(self, url, **kw):
        return self._call("PATCH", url, kw)

    def _call(self, method, url, kw):
        body = kw.get("json")
        files = []
        if body is None and kw.get("data") is not None:
            for options, _headers, value in kw["data"]._fields:
                if options["name"] == "payload_json":
                    body = json.loads(value)
                else:
                    files.append({"filename": options["filename"], "size": len(value)})
        self.requests.append((method, url, dict(kw.get("headers") or {}), body, "timeout" in kw))
        return Call(lambda: self._answer(method, url, body, files))

    def posts(self, webhook=None):
        """Message posts, to a webhook address or to a channel."""
        out = []
        for method, url, headers, body, _ in self.requests:
            hooked = "/webhooks/" in url and "/channels/" not in url
            plain = url.endswith("/messages")
            if method == "POST" and (hooked or plain) and webhook in (None, hooked):
                out.append(body)
        return out

    async def _answer(self, method, url, body, files):
        path = url[len(API):] if url.startswith(API) else url
        route = path.split("?")[0].strip("/").split("/")
        if method == "GET" and route == ["oauth2", "applications", "@me"]:
            return Resp(200, {"id": APP_ID})
        if method == "GET" and route == ["users", "@me"]:
            return Resp(200, {"id": str(BOT_ID)})
        if method == "GET" and route[0] == "users":
            return Resp(200, {"avatar": "abc123"})
        if route[0] == "channels" and route[-1] == "webhooks":
            if self.forbid_hooks:
                return Resp(403, {"message": "Missing Permissions", "code": 50013})
            hooks = self.hooks.setdefault(route[1], [])
            if method == "GET":
                return Resp(200, hooks)
            wid = self.snowflake()
            hooks.append({"id": wid, "token": HOOK_SECRET, "name": body["name"],
                          "application_id": APP_ID})
            return Resp(200, hooks[-1])
        if route[0] == "channels" and "messages" in route:
            channel = route[1]
            if method == "GET" and route[-1] == "messages":
                mine = [m for m in self.messages if m["channel_id"] == channel]
                return Resp(200, list(reversed(mine))[:50])
            if method == "GET":
                found = [m for m in self.messages if m["id"] == route[-1]]
                return Resp(200, found[0]) if found else Resp(404, {})
            if method == "POST" and route[-1] == "messages":
                return await self._post(channel, None, body, files)
            return Resp(204, {})
        if route[0] == "webhooks" and method == "POST":
            wid = route[1]
            channel = next((c for c, hooks in self.hooks.items()
                            if any(h["id"] == wid for h in hooks)), None)
            if channel is None:
                return Resp(404, {"message": "Unknown Webhook", "code": 10015})
            return await self._post(channel, wid, body, files)
        return Resp(204, {})

    async def _post(self, channel, webhook_id, body, files):
        outcome = self.script.pop(0) if self.script else "ok"
        if outcome == "down":
            raise ConnectionError(f"cannot reach {HOOK_SECRET}")
        if isinstance(outcome, int):
            return Resp(outcome, {"message": f"error {outcome}", "code": 1,
                                  "retry_after": 0})
        author = {"id": webhook_id, "username": body.get("username"), "bot": True} \
            if webhook_id else {"id": str(BOT_ID), "username": "bot", "bot": True}
        message = {"id": self.snowflake(), "channel_id": channel, "author": author,
                   "webhook_id": webhook_id, "content": (body.get("content") or "").strip(),
                   "attachments": [dict(f, id=self.snowflake(),
                                        url="https://cdn.discordapp.com/attachments/1/2/f")
                                   for f in files]}
        self.messages.append(message)
        if self.gateway:
            await self.gateway(message)
        if outcome == "lost":
            raise asyncio.TimeoutError()
        return Resp(200, message)


# --- the gateway's side ------------------------------------------------------

class Author:
    def __init__(self, i, bot, name):
        self.id, self.bot, self.display_name = i, bot, name

    def __eq__(self, other):
        return getattr(other, "id", object()) == self.id

    def __hash__(self):
        return hash(self.id)


class GatewayMessage:
    def __init__(self, raw):
        a = raw["author"]
        self.id = int(raw["id"])
        self.author = Author(int(a["id"]), a["bot"], a["username"])
        self.channel = type("C", (), {"id": int(raw["channel_id"]), "name": "general"})()
        self.guild = type("G", (), {"id": GUILD, "name": "Test Guild"})()
        self.content = raw["content"]
        self.webhook_id = int(raw["webhook_id"]) if raw.get("webhook_id") else None
        self.attachments = [type("A", (), dict(a, content_type="text/plain"))()
                            for a in raw.get("attachments", [])]
        self.created_at = datetime.now(timezone.utc)
        self.mentions, self.reference, self.embeds = [], None, []


class Event:
    def __init__(self, **kw):
        self.__dict__.update(kw)


# --- the rig -----------------------------------------------------------------

class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.ahead = 0.0
        self.log_lines = []
        self.responses = []
        self.enqueued = []

    def clock(self):
        return time.time() + self.ahead

    async def start(self):
        import aiohttp
        (self.tmp / "config").mkdir()
        (self.tmp / "logs").mkdir()
        (self.tmp / "config" / "agents.yaml").write_text(yaml.safe_dump(AGENTS, sort_keys=False))
        (self.tmp / "config" / "channels.json").write_text(json.dumps(CHANNELS))

        ags = self.ags = _load("ags_chat_flow", PACKAGE_ROOT / "bin" / "agent-server.py", self.tmp)
        ags.AGENT_SERVER_TOKEN = TOKEN
        ags.OWNER_DISCORD_ID = str(OWNER_ID)
        ags.OUTBOX_CLOCK = self.clock
        await ags.load_config()
        await ags.init_db()
        ags.AGENT_TOKENS.clear()
        ags.AGENT_TOKENS["main"] = BOT_TOKEN
        self.discord = ags.http_session = FakeDiscord(self.clock)
        self.monkeypatch.setattr(ags.turn_loop, "notify_enqueued",
                                 lambda state, agent, channel_id: self.enqueued.append(agent))

        rig = self

        class Capture(logging.Handler):
            def emit(self, record):
                rig.log_lines.append(record.getMessage())
        self.handler = Capture(level=logging.DEBUG)
        ags.log.addHandler(self.handler)

        self.server = TestServer(ags.create_app(with_lifecycle=False))
        await self.server.start_server()
        self.client = aiohttp.ClientSession(headers={"Authorization": f"Bearer {TOKEN}"})

        relay = self.relay = _load("relay_chat_flow", PACKAGE_ROOT / "bin" / "relay.py", self.tmp)
        relay.AGENT_SERVER_URL = str(self.server.make_url("")).rstrip("/")
        relay.AGENT_SERVER_TOKEN = TOKEN
        relay.discord_id_to_agent = {BOT_ID: "main"}
        relay.load_config()

        class Adapter(relay.DiscordAdapter):
            user = Author(BOT_ID, True, "bot")

        a = self.adapter = Adapter.__new__(Adapter)
        a.http_session = aiohttp.ClientSession()
        a.server_ids = {str(GUILD)}
        a.reply_gate = relay.ReplyGate()
        a.channel_context = relay.channel_context.ChannelContext()
        a.guest_budget = relay.GuestBudget()
        a.webhook_store = relay.chat_mirror.WebhookStore(
            relay.chat_mirror.webhook_store_path(self.tmp))
        a._intent_warned = True
        a.routed = []

        async def capture(message):
            return None

        async def send(message, route):
            a.routed.append(route)

        async def notice(payload):
            return None

        a.capture_message, a.send_to_agent_server, a._reaction_notice = capture, send, notice

    async def stop(self):
        self.ags.log.removeHandler(self.handler)
        await self.settle()
        await self.adapter.http_session.close()
        await self.client.close()
        await self.server.close()
        await self.ags.db.close()
        if self.ags._outbox_conn is not None:
            self.ags._outbox_conn.close()

    async def settle(self):
        while self.adapter.__dict__.get("chat_events"):
            await asyncio.gather(*list(self.adapter.chat_events))

    async def hear(self, raw):
        """The gateway delivers one message to the relay."""
        await self.adapter.on_message(GatewayMessage(raw))
        await self.settle()

    async def hear_all(self):
        for raw in list(self.discord.messages):
            await self.hear(raw)

    async def call(self, method, path, **kw):
        async with self.client.request(method, self.server.make_url(path), **kw) as resp:
            text = await resp.text()
            self.responses.append(text)
            return resp.status, json.loads(text)

    async def type(self, content, message_id="dash-1", channel_id=GENERAL, attachments=None):
        status, body = await self.call("POST", "/message", json={
            "agent": "main", "channel": "general", "channel_id": channel_id,
            "server": "dashboard", "author": "Sam", "author_id": str(OWNER_ID),
            "content": content, "message_id": message_id, "mirror_to_discord": True,
            "attachments": attachments or []})
        assert status == 202, body
        return body

    async def send(self, advance=0.0):
        self.ahead += advance
        sent = await self.ags.outbox_pass()
        await self.settle()
        return sent

    async def drain(self):
        for _ in range(10):
            if not await self.send(advance=4000.0):
                return

    async def rows(self):
        return [dict(r) for r in await self.ags.db.execute_fetchall(
            "SELECT * FROM channel_messages ORDER BY id")]

    async def parts(self, message_id):
        return await self.ags.chat.parts(message_id)

    def outbox(self):
        return [dict(r) for r in self.ags._outbox_store().execute("SELECT * FROM outbox")]


def run(tmp_path, monkeypatch, scenario):
    async def body():
        rig = Rig(tmp_path, monkeypatch)
        await rig.start()
        try:
            await scenario(rig)
        finally:
            await rig.stop()
    asyncio.run(body())


class Restart(BaseException):
    """The process dies: nothing may catch it."""


# --- one row for each message, sent once -------------------------------------

@pytest.mark.parametrize("order", ["echo_first", "echo_last", "restart"])
def test_typed_once_is_one_row_one_post_one_enqueue(tmp_path, monkeypatch, order):
    async def scenario(rig):
        early = []
        if order == "echo_first":
            async def gateway(message):
                await rig.hear(message)
                early.append([r["message_id"] for r in await rig.rows()])
            rig.discord.gateway = gateway

        body = await rig.type("hello there")
        assert body["discord_status"] == "sending"
        assert rig.discord.requests == [], "the browser must not wait for Discord"

        if order == "restart":
            def die(*a, **kw):
                raise Restart()
            with monkeypatch.context() as m:
                m.setattr(rig.ags.outbox_lib, "record_chunk", die)
                with pytest.raises(Restart):
                    await rig.ags.outbox_pass()
            conn = rig.ags._outbox_store()
            rig.ags.outbox_lib.recover_sending(conn, rig.clock())
        await rig.send(advance=1.0)
        await rig.hear_all()

        assert early == ([["dash-1"]] if order == "echo_first" else []), \
            "no second row, not even before the send call returns"
        assert len(rig.discord.posts()) == 1
        (row,) = await rig.rows()
        assert row["message_id"] == "dash-1" and row["status"] == "sent"
        assert row["author"] == "Sam" and row["source"] == "dashboard"
        assert [p["discord_id"] for p in await rig.parts("dash-1")] == \
            [rig.discord.messages[0]["id"]]
        assert rig.enqueued == ["main"]
        assert rig.adapter.routed == []
        queued = await rig.ags.db.execute_fetchall("SELECT COUNT(*) FROM message_queue")
        assert queued[0][0] == 1
        assert [o["status"] for o in rig.outbox()] == ["delivered"]
    run(tmp_path, monkeypatch, scenario)


@pytest.mark.parametrize("outcome", ["lost", "down"])
def test_a_post_with_no_answer_is_delivered_once(tmp_path, monkeypatch, outcome):
    async def scenario(rig):
        rig.discord.script = [outcome]
        await rig.type("only once")
        await rig.send()
        assert (await rig.rows())[0]["status"] == "pending_discord"
        assert rig.ags.discord_outage_since is not None
        await rig.send(advance=120.0)

        assert [m["content"] for m in rig.discord.messages] == ["only once"]
        assert len(rig.discord.posts()) == (1 if outcome == "lost" else 2)
        assert (await rig.rows())[0]["status"] == "sent"
        assert len(await rig.parts("dash-1")) == 1
        assert rig.ags.discord_outage_since is None
    run(tmp_path, monkeypatch, scenario)


def test_it_waits_when_the_channel_cannot_be_read(tmp_path, monkeypatch):
    async def scenario(rig):
        rig.discord.script = ["lost"]
        await rig.type("careful")
        await rig.send()
        real = rig.discord._answer

        async def unreadable(method, url, body, files):
            if method == "GET" and url.endswith("/messages?limit=50"):
                return Resp(500, {})
            return await real(method, url, body, files)
        rig.discord._answer = unreadable
        await rig.send(advance=120.0)
        assert len(rig.discord.posts()) == 1
        rig.discord._answer = real
        await rig.send(advance=1000.0)
        assert len(rig.discord.posts()) == 1
        assert (await rig.rows())[0]["status"] == "sent"
    run(tmp_path, monkeypatch, scenario)


def test_the_same_words_sent_before_are_not_taken_for_this_post(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.type("ok", message_id="dash-1")
        await rig.send()
        rig.discord.script = ["down"]
        await rig.type("ok", message_id="dash-2")
        await rig.send(advance=1.0)
        await rig.send(advance=120.0)
        assert len(rig.discord.messages) == 2
        assert (await rig.parts("dash-1")) != (await rig.parts("dash-2"))
    run(tmp_path, monkeypatch, scenario)


def test_every_request_has_a_time_limit(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.type("x" * 10)
        await rig.send()
        assert all(timed for *_, timed in rig.discord.requests)
    run(tmp_path, monkeypatch, scenario)


def test_three_thousand_characters_are_two_posts_and_one_row(tmp_path, monkeypatch):
    async def scenario(rig):
        text = " ".join(["word"] * 600)
        assert len(text) > 2900
        await rig.type(text)
        await rig.send()
        await rig.hear_all()
        posts = rig.discord.posts()
        assert len(posts) == 2 and all(len(p["content"]) <= 2000 for p in posts)
        (row,) = await rig.rows()
        assert row["content"] == text and len(await rig.parts("dash-1")) == 2
    run(tmp_path, monkeypatch, scenario)


# --- refusals ----------------------------------------------------------------

def test_a_refused_message_is_failed_and_can_be_sent_again(tmp_path, monkeypatch):
    async def scenario(rig):
        rig.discord.script = [400]
        await rig.type("refused")
        await rig.send()
        (row,) = await rig.rows()
        assert row["status"] == "failed" and "Discord refused it" in row["fail_reason"]
        await rig.drain()
        assert len(rig.discord.posts()) == 1

        status, _ = await rig.call("POST", "/chat/retry",
                                   json={"message_id": "dash-1", "channel_id": GENERAL})
        assert status == 200
        await rig.drain()
        assert (await rig.rows())[0]["status"] == "sent"
        assert len(rig.discord.messages) == 1
    run(tmp_path, monkeypatch, scenario)


def test_a_rate_limit_is_not_an_outage(tmp_path, monkeypatch):
    async def scenario(rig):
        rig.discord.script = [429]
        await rig.type("slow down")
        await rig.send()
        assert rig.ags.discord_outage_since is None
        assert (await rig.rows())[0]["status"] == "pending_discord"
        await rig.drain()
        assert len(rig.discord.messages) == 1
    run(tmp_path, monkeypatch, scenario)


def test_a_removed_webhook_is_made_again_once(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.type("first", message_id="dash-1")
        await rig.send()
        rig.discord.hooks[GENERAL].clear()
        await rig.type("second", message_id="dash-2")
        await rig.send()
        assert [m["content"] for m in rig.discord.messages] == ["first", "second"]
        assert len(rig.discord.hooks[GENERAL]) == 1
        assert rig.discord.messages[1]["webhook_id"] == rig.discord.hooks[GENERAL][0]["id"]
    run(tmp_path, monkeypatch, scenario)


def test_without_the_permission_the_bot_posts_and_the_line_goes_away_later(tmp_path, monkeypatch):
    async def scenario(rig):
        rig.discord.forbid_hooks = True
        await rig.type("by the bot")
        await rig.send()
        await rig.hear_all()
        assert rig.discord.messages[0]["content"] == "**Sam:** by the bot"
        (row,) = await rig.rows()
        assert row["content"] == "by the bot"

        async def missing():
            _, body = await rig.call("GET", "/chat/channels")
            return {c["name"]: c["missing_manage_webhooks"] for c in body["channels"]}["general"]
        assert await missing() is True

        rig.discord.forbid_hooks = False
        assert await missing() is True      # not looked for again before ten minutes
        rig.ags.webhook_missing_perm[GENERAL] -= 601
        await missing()
        await asyncio.gather(*list(rig.ags._permission_checks.values()))
        assert await missing() is False
    run(tmp_path, monkeypatch, scenario)


def test_a_channel_belongs_to_the_agent_whose_shard_lists_it(tmp_path, monkeypatch):
    """setup.sh writes channels.json without default_agent; agents.yaml says who answers."""
    async def scenario(rig):
        rig.ags.channels_config = {"channels": {
            "signals": {"id": "777"}, "general": {"id": GENERAL}, "old": {"id": "778", "default_agent": "main"}}}
        rig.ags.shard_specs[:] = [rig.ags.shards_lib.ShardSpec("main", "main", ("general",), True)]
        _, body = await rig.call("GET", "/chat/channels")
        assert {c["name"]: c["default_agent"] for c in body["channels"]} == {
            "general": "main", "signals": "", "old": "main"}
    run(tmp_path, monkeypatch, scenario)


def test_only_a_webhook_of_our_application_is_taken_over(tmp_path, monkeypatch):
    async def scenario(rig):
        rig.discord.hooks[GENERAL] = [{"id": "123", "token": "other", "application_id": "999",
                                       "name": "Karakos Dashboard"}]
        await rig.type("mine")
        await rig.send()
        assert rig.discord.messages[0]["webhook_id"] != "123"
    run(tmp_path, monkeypatch, scenario)


@pytest.mark.parametrize("with_file", [False, True])
def test_the_webhook_address_and_the_bot_token_stay_apart(tmp_path, monkeypatch, with_file):
    async def scenario(rig):
        attachments = []
        if with_file:
            folder = rig.tmp / "data" / "attachments"
            folder.mkdir(parents=True)
            (folder / "0123abcd-note.txt").write_text("a note")
            attachments = [{"filename": "note.txt", "size": 6, "content_type": "text/plain",
                            "local_path": str(folder / "0123abcd-note.txt")}]
        rig.discord.script = ["down", 413 if with_file else 500, "ok"]
        await rig.type("secret keeping", attachments=attachments)
        await rig.drain()

        hooked = [r for r in rig.discord.requests
                  if "/webhooks/" in r[1] and "/channels/" not in r[1]]
        assert hooked and all("Authorization" not in headers for _, _, headers, _, _ in hooked)
        if with_file:
            assert hooked[0][3]["attachments"] == [{"id": 0, "filename": "note.txt"}]
            assert "files not sent" in rig.discord.messages[-1]["content"]

        await rig.call("GET", "/chat/channels")
        await rig.call("GET", f"/chat/turn-card?channel_id={GENERAL}")
        await rig.call("GET", f"/chat/asks?channel_id={GENERAL}")
        for text in rig.log_lines + rig.responses:
            assert HOOK_SECRET not in text and "/webhooks/" not in text
    run(tmp_path, monkeypatch, scenario)


def test_files_of_a_dashboard_message_are_sent(tmp_path, monkeypatch):
    async def scenario(rig):
        folder = rig.tmp / "data" / "attachments"
        folder.mkdir(parents=True)
        (folder / "0123abcd-photo.png").write_bytes(b"png-bytes")
        await rig.type("(attachment)", attachments=[{
            "filename": "photo.png", "size": 9, "content_type": "image/png",
            "local_path": str(folder / "0123abcd-photo.png")}])
        await rig.send()
        await rig.hear_all()
        (message,) = rig.discord.messages
        assert message["content"] == ""
        assert [a["filename"] for a in message["attachments"]] == ["photo.png"]
        (row,) = await rig.rows()
        assert row["status"] == "sent" and row["content"] == ""
    run(tmp_path, monkeypatch, scenario)


# --- answers, edits, reactions -----------------------------------------------

async def _answer(rig, queue_id="dash-1", text=None):
    text = text or " ".join(["answer"] * 700)
    await rig.ags.post_to_discord("main", GENERAL, text, dead_letter=True,
                                  queue_message_id=queue_id)
    await rig.drain()
    return text


@pytest.mark.parametrize("echo_first", [True, False])
def test_an_answer_in_three_parts_is_one_row(tmp_path, monkeypatch, echo_first):
    async def scenario(rig):
        if echo_first:
            async def gateway(message):
                await rig.hear(message)
            rig.discord.gateway = gateway
        text = await _answer(rig)
        await rig.hear_all()
        assert len(rig.discord.messages) == 3
        (row,) = await rig.rows()
        assert row["message_id"] == "dash-1#reply" and row["author"] == "Robin"
        assert row["content"] == text and row["status"] == "sent"
        assert len(await rig.parts("dash-1#reply")) == 3
    run(tmp_path, monkeypatch, scenario)


def test_edit_delete_and_reaction_reach_a_message_typed_here(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.type("typed here")
        await rig.send()
        await rig.hear_all()
        did = int(rig.discord.messages[0]["id"])

        def raw(**kw):
            return Event(message_id=did, channel_id=int(GENERAL), guild_id=GUILD, **kw)

        await rig.adapter.on_raw_message_edit(raw(data={"content": "typed here", "author": {"bot": True}}))
        await rig.settle()
        assert (await rig.rows())[0]["edited_at"] is None, "same text is not an edit"

        await rig.adapter.on_raw_message_edit(raw(data={"content": "changed", "author": {"bot": True}}))
        await rig.adapter.on_raw_reaction_add(raw(emoji="👍"))
        await rig.settle()
        (row,) = await rig.rows()
        assert row["content"] == "changed" and row["edited_at"]
        assert json.loads(row["reactions"]) == [{"emoji": "👍", "count": 1}]

        other = Event(message_id=did, channel_id=int(GENERAL), guild_id=7, emoji="👍", data={})
        await rig.adapter.on_raw_reaction_add(other)
        await rig.adapter.on_raw_message_delete(other)
        await rig.settle()
        (row,) = await rig.rows()
        assert not row["deleted"] and json.loads(row["reactions"])[0]["count"] == 1

        await rig.adapter.on_raw_message_delete(raw())
        await rig.settle()
        assert (await rig.rows())[0]["deleted"] == 1
    run(tmp_path, monkeypatch, scenario)


def test_two_reactions_at_the_same_time_count_as_two(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.type("react to me")
        await rig.send()
        did = rig.discord.messages[0]["id"]
        await asyncio.gather(*[
            rig.call("POST", "/chat/reaction", json={"message_id": did, "emoji": "👍", "delta": 1})
            for _ in range(2)])
        assert json.loads((await rig.rows())[0]["reactions"]) == [{"emoji": "👍", "count": 2}]
    run(tmp_path, monkeypatch, scenario)


def test_a_stalled_recording_does_not_delay_routing(tmp_path, monkeypatch):
    async def scenario(rig):
        gate = asyncio.Event()
        real = rig.ags.chat.record

        async def slow(*a, **kw):
            await gate.wait()
            return await real(*a, **kw)
        monkeypatch.setattr(rig.ags.chat, "record", slow)
        person = {"id": rig.discord.snowflake(), "channel_id": GENERAL, "content": "hi",
                  "author": {"id": "5", "bot": False, "username": "Sam"}}
        await asyncio.wait_for(rig.adapter.on_message(GatewayMessage(person)), timeout=1)
        assert len(rig.adapter.routed) == 1
        gate.set()
        await rig.settle()
        assert rig.relay.CHAT_EVENT_TIMEOUT_S == 5.0
    run(tmp_path, monkeypatch, scenario)


def test_a_direct_message_is_never_a_channel_message(tmp_path, monkeypatch):
    async def scenario(rig):
        raw = {"id": rig.discord.snowflake(), "channel_id": "5009",
               "content": "between us", "author": {"id": "5", "bot": False, "username": "Sam"}}
        message = GatewayMessage(raw)
        message.guild = None
        message.channel = type("DM", (), {"id": 5009})()
        rig.adapter._record_chat_message(message, None, {})
        await rig.settle()
        (row,) = await rig.rows()
        assert row["is_dm"] == 1 and row["channel_name"] == "" and row["agent"] is None
    run(tmp_path, monkeypatch, scenario)


# --- routes ------------------------------------------------------------------

def test_privacy_is_read_from_private_channels_when_asked(tmp_path, monkeypatch):
    async def scenario(rig):
        _, body = await rig.call("GET", "/chat/channels")
        assert [(c["name"], c["is_private"]) for c in body["channels"]] == \
            [("general", False), ("secret", True)]
        assert [(a["name"], a["label"]) for a in body["agents"]] == \
            [("main", "Robin"), ("helper", "Wren")]
        (rig.tmp / "config" / "channels.json").write_text(
            json.dumps(dict(CHANNELS, private_channels=[GENERAL])))
        _, body = await rig.call("GET", "/chat/channels")
        assert [c["is_private"] for c in body["channels"]] == [True, False]
    run(tmp_path, monkeypatch, scenario)


def test_the_turn_card_needs_a_channel(tmp_path, monkeypatch):
    async def scenario(rig):
        await rig.ags.persist_turn_card(rig.ags.turn_card.TurnCardState(
            turn_id="t-1", agent="main", channel_id=SECRET, started_at=1.0))
        status, _ = await rig.call("GET", "/chat/turn-card")
        assert status == 400
        status, _ = await rig.call("GET", "/chat/turn-card?agent=main")
        assert status == 400
        _, body = await rig.call("GET", f"/chat/turn-card?channel_id={GENERAL}")
        assert body["card"] is None
        _, body = await rig.call("GET", "/chat/turn-card?turn_id=t-1")
        assert body == {"agent": "main", "channel_id": SECRET}
    run(tmp_path, monkeypatch, scenario)


def test_words_of_ones_own_reach_the_waiting_question(tmp_path, monkeypatch):
    async def scenario(rig):
        ask = rig.ags.ask_registry.create(
            agent="main", channel_id=GENERAL, question="Which day?",
            options=["Monday", "Tuesday"], allowed_user_ids=[str(OWNER_ID)])
        _, body = await rig.call("GET", f"/chat/asks?channel_id={GENERAL}")
        assert body["asks"][0]["options"] == ["Monday", "Tuesday"]
        status, _ = await rig.call("POST", "/chat/answer", json={
            "channel_id": GENERAL, "ask_id": ask.ask_id, "text": "Friday", "user_id": "guest"})
        assert status == 409
        status, body = await rig.call("POST", "/chat/answer", json={
            "channel_id": GENERAL, "ask_id": ask.ask_id, "text": "Friday", "owner": True,
            "user_name": "Sam"})
        assert status == 200 and body == {"outcome": "answered"}
        _, polled = await rig.call("GET", f"/ask/{ask.ask_id}")
        assert polled["answer"] == "Friday" and polled["status"] == "answered"
        (row,) = await rig.rows()
        assert row["content"] == "Friday"
        await rig.drain()
        assert [m["content"] for m in rig.discord.messages] == ["Friday"]
    run(tmp_path, monkeypatch, scenario)


def test_a_fresh_attachment_address_is_found_by_any_discord_id(tmp_path, monkeypatch):
    async def scenario(rig):
        folder = rig.tmp / "data" / "attachments"
        folder.mkdir(parents=True)
        (folder / "0123abcd-a.txt").write_text("abc")
        await rig.type("see", attachments=[{"filename": "a.txt", "size": 3,
                                            "local_path": str(folder / "0123abcd-a.txt")}])
        await rig.send()
        att = rig.discord.messages[0]["attachments"][0]["id"]
        status, body = await rig.call(
            "GET", f"/chat/attachment-url?message_id=dash-1&attachment_id={att}")
        assert status == 200 and body["url"].startswith("https://cdn.discordapp.com/")
    run(tmp_path, monkeypatch, scenario)
