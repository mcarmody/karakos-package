"""Tests for lib/turn_card.py, checklist tool, relay Stop button, and restart recovery."""

import asyncio
import contextlib
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PACKAGE_ROOT / "lib"))
sys.path.insert(0, str(PACKAGE_ROOT))

import turn_card  # noqa: E402
import turn_loop  # noqa: E402
from tests.test_turn_card_worker import FakeClock  # noqa: E402

AGENT_SERVER = PACKAGE_ROOT / "bin" / "agent-server.py"
RELAY = PACKAGE_ROOT / "bin" / "relay.py"
TOOLS_SERVER = PACKAGE_ROOT / "mcp" / "tools-server.py"

CHANNEL = "555000555"
OWNER_ID = 111222333
OTHER_ID = 999888777


def _load(name, path, workspace, extra_env=None):
    prev_ws = os.environ.get("WORKSPACE_ROOT")
    prev_extra = {}
    os.environ["WORKSPACE_ROOT"] = str(workspace)
    if extra_env:
        for k, v in extra_env.items():
            prev_extra[k] = os.environ.get(k)
            os.environ[k] = str(v)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    finally:
        if prev_ws is None:
            os.environ.pop("WORKSPACE_ROOT", None)
        else:
            os.environ["WORKSPACE_ROOT"] = prev_ws
        for k, v in prev_extra.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return module


@pytest.fixture
def ags(tmp_path):
    pytest.importorskip("aiohttp")
    for d in ("logs", "data/health/agents", "data/memory"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    mod = _load("ags_turn_card_test", AGENT_SERVER, tmp_path, {
        "AGENT_SERVER_TOKEN": "test-secret-token",
        "OWNER_DISCORD_ID": str(OWNER_ID),
    })
    mod.agent_config = {"main": {"model": "sonnet"}}
    mod.AGENT_TOKENS = {"main": "bot-token-main"}
    mod.agent_states["main"] = "IDLE"
    mod.active_turn_cards.clear()
    mod.turn_cards_by_id.clear()
    return mod


# ---------------------------------------------------------------------------
# Render: every state against stored payloads
# ---------------------------------------------------------------------------

def test_render_working_with_list():
    st = turn_card.TurnCardState(
        turn_id="t-work",
        agent="main",
        channel_id=CHANNEL,
        status="working",
        title="Plan the week's dinners",
        started_at=1000.0,
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done", started_at=1000.0, ended_at=1040.0),
            turn_card.ChecklistItem("Pick dinners without nuts", "active", detail="Reading lemon-chicken.md", started_at=1040.0),
            turn_card.ChecklistItem("Write the shopping list", "pending"),
        ],
    )
    payload = turn_card.render(st, now=1120.0)
    assert payload == {
        "flags": 1 << 15,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": 17,
                "accent_color": 0xF9E0AF,
                "components": [
                    {"type": 10, "content": "**Plan the week's dinners**\n-# Working, 1 of 3 done"},
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": (
                            "☑ Read the recipes folder · *40 s*\n"
                            "▸ **Pick dinners without nuts**\n"
                            "-# Reading lemon-chicken.md\n"
                            "☐ Write the shopping list"
                        ),
                    },
                    {"type": 14, "divider": True, "spacing": 1},
                    {"type": 10, "content": "-# Started <t:1000:R>"},
                    {
                        "type": 1,
                        "components": [
                            {"type": 2, "style": 2, "label": "Stop", "custom_id": "kcard:stop:t-work"}
                        ],
                    },
                ],
            }
        ],
    }
    assert "content" not in payload
    assert "embeds" not in payload


def test_render_working_no_list():
    st = turn_card.TurnCardState(
        turn_id="t-bare",
        status="working",
        step_count=11,
        last_step="Searching the web for tomato leaf curl",
        started_at=1000.0,
    )
    payload = turn_card.render(st, now=1060.0)
    assert payload == {
        "flags": 1 << 15,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": 17,
                "accent_color": 0xF9E0AF,
                "components": [
                    {"type": 10, "content": "**Working**\n-# 11 steps so far"},
                    {"type": 10, "content": "Searching the web for tomato leaf curl"},
                    {"type": 10, "content": "-# Started <t:1000:R>"},
                    {
                        "type": 1,
                        "components": [
                            {"type": 2, "style": 2, "label": "Stop", "custom_id": "kcard:stop:t-bare"}
                        ],
                    },
                ],
            }
        ],
    }


def test_render_waiting_for_you():
    st = turn_card.TurnCardState(
        turn_id="t-wait",
        status="waiting",
        title="Plan the week's dinners",
        started_at=1000.0,
        asked_at=1180.0,
        question="Is Friday or Sunday better for fish?",
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done", started_at=1000.0, ended_at=1040.0),
            turn_card.ChecklistItem("Pick dinners without nuts", "done", started_at=1040.0, ended_at=1160.0),
            turn_card.ChecklistItem("Choose a day for the fish", "active", started_at=1160.0),
            turn_card.ChecklistItem("Write the shopping list", "pending"),
        ],
    )
    payload = turn_card.render(st, now=1240.0)
    assert payload == {
        "flags": 1 << 15,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": 17,
                "accent_color": 0x5865F2,
                "components": [
                    {"type": 10, "content": "**Plan the week's dinners**\n-# Waiting for your answer, 2 of 4 done"},
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": (
                            "☑ Read the recipes folder · *40 s*\n"
                            "☑ Pick dinners without nuts · *2 min*\n"
                            "▸ **Choose a day for the fish**\n"
                            "☐ Write the shopping list"
                        ),
                    },
                    {"type": 14, "divider": True, "spacing": 1},
                    {"type": 10, "content": "> Is Friday or Sunday better for fish?"},
                    {"type": 10, "content": "-# Asked <t:1180:R>"},
                ],
            }
        ],
    }


def test_render_done():
    st = turn_card.TurnCardState(
        turn_id="t-ok",
        status="done",
        title="Plan the week's dinners",
        started_at=1000.0,
        ended_at=1240.0,
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done", started_at=1000.0, ended_at=1040.0),
            turn_card.ChecklistItem("Pick dinners without nuts", "done", started_at=1040.0, ended_at=1160.0),
            turn_card.ChecklistItem("Write the shopping list", "done", started_at=1160.0, ended_at=1220.0),
        ],
    )
    payload = turn_card.render(st, now=1240.0)
    assert payload == {
        "flags": 1 << 15,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": 17,
                "accent_color": 0x4FAE6A,
                "components": [
                    {"type": 10, "content": "**Done: Plan the week's dinners**\n-# 3 of 3 done, 4 min"},
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": (
                            "☑ Read the recipes folder · *40 s*\n"
                            "☑ Pick dinners without nuts · *2 min*\n"
                            "☑ Write the shopping list · *1 min*"
                        ),
                    },
                ],
            }
        ],
    }


def test_render_finished_with_open_item_never_says_done():
    st = turn_card.TurnCardState(
        turn_id="t-part",
        status="done",  # intentionally "done" with a failed item: must downgrade to partial
        title="Plan the week's dinners",
        started_at=1000.0,
        ended_at=1360.0,
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done", started_at=1000.0, ended_at=1040.0),
            turn_card.ChecklistItem("Pick dinners without nuts", "done", started_at=1040.0, ended_at=1160.0),
            turn_card.ChecklistItem("Write the shopping list", "failed", note="the list service did not answer"),
        ],
    )
    payload = turn_card.render(st, now=1360.0)
    container = payload["components"][0]
    assert container["accent_color"] == 0xF9E0AF
    heading = container["components"][0]["content"]
    assert heading.startswith("**Finished with one item open**")
    assert "Done:" not in heading
    assert "2 of 3 done, 6 min" in heading
    assert "✖ Write the shopping list · *the list service did not answer*" in container["components"][2]["content"]


def test_render_stopped():
    st = turn_card.TurnCardState(
        turn_id="t-stop",
        status="stopped",
        title="Plan the week's dinners",
        stopped_by="Owner",
        started_at=1000.0,
        ended_at=1100.0,
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done", started_at=1000.0, ended_at=1040.0),
            turn_card.ChecklistItem("Pick dinners without nuts", "pending"),
            turn_card.ChecklistItem("Write the shopping list", "pending"),
        ],
    )
    payload = turn_card.render(st, now=1100.0)
    assert payload == {
        "flags": 1 << 15,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": 17,
                "accent_color": 0xF38BA8,
                "components": [
                    {"type": 10, "content": "**Stopped: Plan the week's dinners**\n-# Owner stopped it, 1 of 3 done"},
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": (
                            "☑ Read the recipes folder · *40 s*\n"
                            "☐ Pick dinners without nuts\n"
                            "☐ Write the shopping list"
                        ),
                    },
                ],
            }
        ],
    }


@pytest.mark.parametrize("status,in_progress", [
    ("working", True), ("waiting", True),
    ("stopped", False), ("asked", False), ("partial", False)])
def test_no_step_reads_as_in_progress_on_an_ended_card(status, in_progress):
    st = turn_card.TurnCardState(
        turn_id="t-ended", status=status, title="Plan the week's dinners",
        started_at=1000.0, question="Friday or Sunday?",
        items=[
            turn_card.ChecklistItem("Read the recipes folder", "done"),
            turn_card.ChecklistItem("Pick dinners without nuts", "active",
                                    detail="Reading lemon-chicken.md"),
        ],
    )
    text = json.dumps(turn_card.render(st, now=1100.0), ensure_ascii=False)
    assert ("▸" in text) is in_progress
    assert ("Reading lemon-chicken.md" in text) is in_progress
    assert ("☐ Pick dinners without nuts" in text) is not in_progress


def test_render_18_items_window():
    items = [turn_card.ChecklistItem(f"Step {i + 1}", "done") for i in range(9)]
    items.append(turn_card.ChecklistItem("Step 10", "active", detail="Opening file.txt"))
    items.extend(turn_card.ChecklistItem(f"Step {i + 1}", "pending") for i in range(10, 18))
    st = turn_card.TurnCardState(
        turn_id="t-long",
        status="working",
        title="Move the site",
        items=items,
        started_at=1000.0,
    )
    payload = turn_card.render(st, now=1840.0)
    list_text = payload["components"][0]["components"][2]["content"]
    assert "-# 7 done before these" in list_text
    assert "☑ Step 8" in list_text
    assert "☑ Step 9" in list_text
    assert "▸ **Step 10**" in list_text
    assert "☐ Step 11" in list_text
    assert "☐ Step 12" in list_text
    assert "☐ Step 13" in list_text
    assert "-# 5 more after these" in list_text
    assert "Step 7\n" not in list_text
    assert "Step 14" not in list_text
    assert turn_card.component_count(payload) < 40


def test_render_12_long_items_stays_within_limits():
    items = [
        turn_card.ChecklistItem(f"Item {i + 1} " + ("x" * 600), "done" if i < 3 else ("active" if i == 3 else "pending"),
                                detail="d" * 400 if i == 3 else "")
        for i in range(12)
    ]
    st = turn_card.TurnCardState(
        turn_id="t-huge",
        status="working",
        title="Long text test",
        items=items,
        started_at=1000.0,
    )
    payload = turn_card.render(st, now=1200.0)
    assert turn_card.component_count(payload) < 40
    assert turn_card.text_length(payload) <= 4000
    # Item counts are preserved even after truncating item text.
    body = payload["components"][0]["components"][0]["content"]
    list_text = payload["components"][0]["components"][2]["content"]
    assert "3 of 12 done" in body
    assert "more after these" in list_text


def test_render_redacts_token_and_neutralizes_mentions_and_backticks():
    fake_tok = "ghp_" + "A" * 36
    st = turn_card.TurnCardState(
        turn_id="t-sec",
        status="working",
        title="Check output",
        items=[
            turn_card.ChecklistItem(
                f"Run {fake_tok} for @everyone and <@&123456> with `whoami` **bold**",
                "active",
            ),
            turn_card.ChecklistItem("Finish up", "pending"),
        ],
        started_at=1000.0,
    )
    payload = turn_card.render(st, now=1010.0)
    raw = json.dumps(payload, ensure_ascii=False)
    assert fake_tok not in raw
    assert "[redacted]" in raw
    assert "@everyone" not in raw
    assert "@\u200beveryone" in raw
    assert "<@&123456>" not in raw
    assert "<@\u200b&123456" in raw
    assert "`" not in payload["components"][0]["components"][2]["content"]
    assert payload["allowed_mentions"] == {"parse": []}


# ---------------------------------------------------------------------------
# Checklist tool & server validation
# ---------------------------------------------------------------------------

def test_checklist_validation():
    assert turn_card.validate_checklist_update({"title": "ab"}) is not None
    assert turn_card.validate_checklist_update({"title": "x" * 61}) is not None
    assert turn_card.validate_checklist_update({"steps": ["only one"]}) is not None
    assert turn_card.validate_checklist_update({"steps": [f"s{i}" for i in range(13)]}) is not None
    assert turn_card.validate_checklist_update({"start": 0}) is not None
    assert turn_card.validate_checklist_update({"title": "Good job", "steps": ["one", "two"], "start": 1}) is None


def test_checklist_endpoint_refuses_non_running_turn(ags):
    async def run():
        from aiohttp.test_utils import TestClient, TestServer
        app = ags.create_app(with_lifecycle=False)
        async with TestClient(TestServer(app)) as client:
            headers = {"Authorization": "Bearer test-secret-token"}
            resp = await client.post("/checklist", headers=headers, json={
                "agent": "main",
                "turn_id": "stale-turn",
                "title": "Do the thing",
                "steps": ["One", "Two"],
            })
            assert resp.status == 409

            ags.STATE.active_turns["main"] = turn_loop.TurnBatch(
                shard="main", rows=[], message_ids=["m1"], channel_id="0",
                content="hi", turn_id="live-turn",
            )
            try:
                resp2 = await client.post("/checklist", headers=headers, json={
                    "agent": "main",
                    "turn_id": "wrong-turn",
                    "title": "Do the thing",
                    "steps": ["One", "Two"],
                })
                assert resp2.status == 409
            finally:
                ags.STATE.active_turns.pop("main", None)

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Stop button: owner, non-owner, old card vs new turn, ended turn
# ---------------------------------------------------------------------------

def _make_interaction(user_id, custom_id, display_name="Owner"):
    replies = []

    class Resp:
        async def send_message(self, content, ephemeral=False):
            replies.append((content, ephemeral))

    return SimpleNamespace(
        type=SimpleNamespace(name="component"),
        user=SimpleNamespace(id=user_id, display_name=display_name, name=display_name),
        data={"custom_id": custom_id},
        response=Resp(),
    ), replies


def test_relay_stop_button_owner_and_non_owner(tmp_path):
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    relay = _load("relay_turn_card_test", RELAY, tmp_path, {
        "OWNER_DISCORD_ID": str(OWNER_ID),
        "DISCORD_BOT_TOKEN": "bot-tok",
    })
    adapter = relay.DiscordAdapter.__new__(relay.DiscordAdapter)
    calls = []

    async def fake_post(path, payload):
        calls.append((path, payload))
        return True, "", {"outcome": "stopped", "stopped": True}

    adapter.agent_server_post_json = fake_post

    # Non-owner gets ephemeral denial, never calls agent server.
    inter_other, replies_other = _make_interaction(OTHER_ID, "kcard:stop:t-123", "Guest")
    handled = asyncio.run(adapter._route_card_stop(inter_other, "kcard:stop:t-123"))
    assert handled is True
    assert calls == []
    assert replies_other == [("Only the owner can stop this turn.", True)]

    # Owner calls /turn-card/stop with turn_id and user_name.
    inter_owner, replies_owner = _make_interaction(OWNER_ID, "kcard:stop:t-123", "Alex")
    handled2 = asyncio.run(adapter._route_card_stop(inter_owner, "kcard:stop:t-123"))
    assert handled2 is True
    assert calls == [("/turn-card/stop", {"turn_id": "t-123", "user_id": str(OWNER_ID), "user_name": "Alex"})]
    assert replies_owner == [("Stopping this turn.", True)]


def test_stop_endpoint_old_card_does_not_stop_new_turn_and_ended_turn(ags):
    async def run():
        from aiohttp.test_utils import TestClient, TestServer
        interrupted_shards = []

        async def fake_interrupt(shard):
            interrupted_shards.append(shard)
            return True

        ags.interrupt_agent = fake_interrupt

        async def noop_post(cid, payload):
            return "msg-1", 200, None

        async def noop_edit(cid, mid, payload):
            return 200, None

        old_card = ags.make_turn_card("main", CHANNEL, "turn-old")
        new_card = ags.make_turn_card("main", CHANNEL, "turn-new")
        # Make turn-new the running turn on main.
        ags.STATE.active_turns["main"] = turn_loop.TurnBatch(
            shard="main", rows=[], message_ids=["m2"], channel_id=CHANNEL,
            content="new", turn_id="turn-new",
        )

        app = ags.create_app(with_lifecycle=False)
        headers = {"Authorization": "Bearer test-secret-token"}
        try:
            async with TestClient(TestServer(app)) as client:
                # Press on old card while new turn runs: must NOT interrupt!
                r_old = await client.post("/turn-card/stop", headers=headers, json={
                    "turn_id": "turn-old", "user_id": str(OWNER_ID), "user_name": "Alex",
                })
                assert r_old.status == 200
                body_old = await r_old.json()
                assert body_old["stopped"] is False
                assert interrupted_shards == []

                # Press on a turn that has just ended.
                r_missing = await client.post("/turn-card/stop", headers=headers, json={
                    "turn_id": "turn-ended", "user_id": str(OWNER_ID), "user_name": "Alex",
                })
                assert r_missing.status == 200
                assert (await r_missing.json())["stopped"] is False

                # Press on current card: interrupts main and records stopped_by.
                r_new = await client.post("/turn-card/stop", headers=headers, json={
                    "turn_id": "turn-new", "user_id": str(OWNER_ID), "user_name": "Alex",
                })
                assert r_new.status == 200
                assert (await r_new.json())["stopped"] is True
                assert interrupted_shards == ["main"]
                assert new_card.state.stopped_by == "Alex"
                assert old_card.state.stopped_by == ""
        finally:
            ags.STATE.active_turns.pop("main", None)

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Restart recovery: one edit, no new message
# ---------------------------------------------------------------------------

def test_restart_recovery_edits_open_card_once_and_never_posts(ags):
    async def run():
        await ags.init_db()
        try:
            open_state = turn_card.TurnCardState(
                turn_id="t-recover",
                agent="main",
                channel_id=CHANNEL,
                message_id="msg-open-1",
                status="working",
                title="Deploy service",
                started_at=1000.0,
                items=[
                    turn_card.ChecklistItem("Build", "done"),
                    turn_card.ChecklistItem("Verify", "active"),
                ],
            )
            await ags.persist_turn_card(open_state, db_status="open")

            posted = []
            edited = []

            async def fake_post(agent, cid, payload):
                posted.append((agent, cid, payload))
                return "msg-dup", 200, None

            async def fake_edit(agent, cid, mid, payload):
                edited.append((agent, cid, mid, payload))
                return 200, None

            ags.post_discord_card = fake_post
            ags.edit_discord_card = fake_edit

            count = await ags.recover_open_turn_cards()
            assert count == 1
            await asyncio.wait([c.worker for c in ags.live_turn_cards])
            assert posted == []
            assert len(edited) == 1
            assert edited[0][2] == "msg-open-1"
            assert edited[0][3]["components"][0]["components"][0]["content"] == (
                "**Stopped: Deploy service**\n-# A restart stopped it, 1 of 2 done")

            # Second boot sees it closed: no repeat edit, no post.
            assert await ags.recover_open_turn_cards() == 0
            assert len(edited) == 1
            assert posted == []
        finally:
            await ags.db.close()
            ags.db = None

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Discord 500 on every card call: answer is still posted
# ---------------------------------------------------------------------------

class _FakeStdin:
    def write(self, data):
        pass

    async def drain(self):
        return None


class _FakeStdout:
    def __init__(self, lines):
        self._lines = list(lines)

    async def readline(self):
        return self._lines.pop(0) if self._lines else b""


class _FakeProc:
    def __init__(self, lines):
        self.stdin = _FakeStdin()
        self.stdout = _FakeStdout(lines)
        self.pid = 4242


def _assistant_tool(*calls):
    return json.dumps({
        "type": "assistant",
        "message": {"content": [
            {"type": "tool_use", "name": name, "input": inp}
            for name, inp in calls
        ]},
    }).encode() + b"\n"


def _result(text="final answer"):
    return json.dumps({
        "type": "result", "session_id": "s1", "result": text,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }).encode() + b"\n"


def test_discord_500_on_all_card_calls_still_posts_answer(ags):
    async def run():
        await ags.init_db()
        try:
            answer_posts = []

            async def fail_post(agent, cid, payload):
                return None, 500, None

            async def fail_edit(agent, cid, mid, payload):
                return 500, None

            async def fake_post_answer(agent, cid, content, reply_to=None,
                                       dead_letter=False, queue_message_id=None):
                answer_posts.append(content)
                return "ans-1"

            async def noop(*a, **kw):
                return None

            ags.post_discord_card = fail_post
            ags.edit_discord_card = fail_edit
            ags.post_to_discord = fake_post_answer
            ags.start_typing = noop
            ags.stop_typing = noop
            ags.send_to_agent = lambda *a, **kw: asyncio.sleep(0, result=True)
            ags.post_cost_update = noop
            ags.update_session_tokens = noop
            ags.update_session_context = noop
            ags.agent_processes["main"] = _FakeProc([
                _assistant_tool(("Bash", {"command": "echo hi"})),
                _result("Here is the answer."),
            ])

            batch = turn_loop.TurnBatch(
                shard="main",
                rows=[],
                message_ids=[],
                channel_id=CHANNEL,
                content="say hi",
            )
            res = await turn_loop.run_turn(ags.STATE, "main", batch)
            await turn_loop.finish_turn(ags.STATE, "main", res)
            assert answer_posts == ["Here is the answer."]
        finally:
            await ags.db.close()
            ags.db = None

    asyncio.run(run())


# ---------------------------------------------------------------------------
# No tools -> no card; tool_streaming: false -> no card
# ---------------------------------------------------------------------------

def test_turn_without_tools_posts_no_card(ags):
    async def run():
        card_posts = []

        async def fake_post(agent, cid, payload):
            card_posts.append(payload)
            return "msg-1", 200, None

        ags.post_discord_card = fake_post
        ags.agent_processes["main"] = _FakeProc([_result("just text")])
        text, _ = await ags.read_agent_response("main", CHANNEL, ["m1"])
        assert text == "just text"
        assert card_posts == []

    asyncio.run(run())


def test_tool_streaming_false_posts_no_card(ags):
    async def run():
        card_posts = []

        async def fake_post(agent, cid, payload):
            card_posts.append(payload)
            return "msg-1", 200, None

        ags.post_discord_card = fake_post
        ags.agent_config = {"main": {"model": "sonnet", "tool_streaming": False}}
        ags.agent_processes["main"] = _FakeProc([
            _assistant_tool(("Bash", {"command": "ls"})),
            _result("done"),
        ])
        text, _ = await ags.read_agent_response("main", CHANNEL, ["m1"])
        assert text == "done"
        assert card_posts == []

    asyncio.run(run())


def test_checklist_tool_is_advertised_in_tools_server(tmp_path):
    mod = _load("tools_checklist_test", TOOLS_SERVER, tmp_path)
    tool = next((t for t in mod.CORE_TOOLS if t["name"] == "checklist"), None)
    assert tool is not None
    props = tool["inputSchema"]["properties"]
    assert set(("title", "steps", "start", "done", "failed", "add")) <= set(props)
    assert "turn_id" not in props
    assert mod.validate_args({"done": [1, 2], "failed": 3}, tool["inputSchema"]) is None


def test_checklist_tool_takes_the_turn_from_the_server_only(tmp_path, monkeypatch):
    mod = _load("tools_checklist_turn_test", TOOLS_SERVER, tmp_path)
    monkeypatch.setenv("KARAKOS_TURN_ID", "from-env")
    calls = []

    def fake_request(method, path, payload=None, timeout=15.0):
        calls.append((method, path, payload))
        return 200, ({"turn_id": "from-server"} if method == "GET" else {"status": "ok"})

    mod.agent_server_request = fake_request
    assert mod.checklist({"agent": "main", "turn_id": "from-call", "done": 1}) == {"status": "ok"}
    assert calls[-1][2] == {"agent": "main", "turn_id": "from-server", "done": 1}


# ---------------------------------------------------------------------------
# Real runs of the turn loop, with a fake CLI, a fake Discord and a fake clock
# ---------------------------------------------------------------------------

FAKE_TOKEN = "ghp_" + "Z" * 36
HEADERS = {"Authorization": "Bearer test-secret-token"}
THREE = {"title": "Plan the dinners", "steps": ["Read", "Pick", "Write"], "done": 1, "start": 2}
HANG = object()


class _Script:
    """The CLI's stdout: event lines, awaitables to run between them, errors to
    raise. HANG waits for ever. The end of the list is the end of the process."""

    def __init__(self, steps):
        self.steps = list(steps)

    async def readline(self):
        await asyncio.sleep(0)
        while self.steps:
            step = self.steps.pop(0)
            if step is HANG:
                await asyncio.Event().wait()
            if isinstance(step, bytes):
                return step
            if isinstance(step, BaseException):
                raise step
            await step()
        return b""


def _tool_result(call_id, text, is_error=False):
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": call_id, "content": text,
         "is_error": is_error}]}}).encode() + b"\n"


def _ask(call_id="toolu_1", name="mcp__karakos-tools__ask"):
    return json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": call_id, "name": name,
         "input": {"title": "Fish", "problem": "Friday or Sunday?",
                   "question": "Friday or Sunday?"}}]}}).encode() + b"\n"


class _World:
    def __init__(self, ags):
        self.ags = ags
        self.clock = FakeClock()
        self.posts, self.edits, self.answers = [], [], []
        self.post_answer = lambda: ("card-1", 200, None)
        self.edit_answer = lambda: (200, None)

        async def post(agent, cid, payload):
            self.posts.append(payload)
            answer = self.post_answer()
            return await answer if asyncio.iscoroutine(answer) else answer

        async def edit(agent, cid, mid, payload):
            self.edits.append(payload)
            answer = self.edit_answer()
            return await answer if asyncio.iscoroutine(answer) else answer

        async def answer_post(agent, cid, content, **kw):
            self.answers.append((self.clock.now, content))
            return "answer-1"

        async def noop(*a, **kw):
            return None

        async def sent(*a, **kw):
            ags.agent_states["main"] = "PROCESSING"
            return True

        io = ags._turn_card_io
        ags._turn_card_io = lambda shard: {
            **io(shard), "clock": self.clock.time, "wall_clock": self.clock.time,
            "sleep_fn": self.clock.sleep}
        ags.post_discord_card, ags.edit_discord_card = post, edit
        ags.post_to_discord, ags.send_to_agent = answer_post, sent
        for name in ("start_typing", "stop_typing", "post_cost_update",
                     "update_session_tokens", "update_session_context",
                     "kill_agent_subprocess", "start_agent_subprocess"):
            setattr(ags, name, noop)

    async def settle(self):
        """Let tasks run, and the database thread finish what it was given."""
        for _ in range(3):
            await self.clock.settle()
            await self.ags.db.execute_fetchall("SELECT 1")
        await self.clock.settle()

    async def advance(self, seconds):
        await self.settle()
        await self.clock.advance(seconds)
        await self.settle()

    def batch(self, **kw):
        return turn_loop.TurnBatch(shard="main", rows=[], message_ids=[],
                                   channel_id=CHANNEL, content="x", **kw)

    async def turn(self, *steps, batch=None):
        self.ags.agent_processes["main"] = _FakeProc([])
        self.ags.agent_processes["main"].stdout = _Script(steps)
        batch = batch or self.batch()
        result = await turn_loop.run_turn(self.ags.STATE, "main", batch)
        await turn_loop.finish_turn(self.ags.STATE, "main", result)
        return batch

    def checklist(self, args, expect="ok"):
        async def call():
            response = await self.ags.handle_checklist_update(_Request({"agent": "main", **args}))
            assert json.loads(response.body)["status"] == expect, response.body
        return call

    def card(self):
        """The newest state Discord was given."""
        return (self.edits or self.posts)[-1]["components"][0]

    def head(self):
        return self.card()["components"][0]["content"]

    async def rows(self):
        return await self.ags.db.execute_fetchall(
            "SELECT status, message_id, state_json FROM turn_cards ORDER BY created_at")


class _Request:
    def __init__(self, data):
        self.headers, self._data = HEADERS, data

    async def json(self):
        return self._data


def _in_world(ags, scenario):
    async def run():
        await ags.init_db()
        try:
            await scenario(_World(ags))
        finally:
            await ags.db.close()
            ags.db = None

    asyncio.run(run())


def _named(n):
    return [("Read", {"file_path": f"/srv/{i}.md"}) for i in range(n)]


def test_on_tool_call_returns_and_the_answer_goes_out_though_discord_never_answers(ags):
    async def scenario(w):
        w.post_answer = lambda: asyncio.Event().wait()
        read = []

        async def mark():
            read.append(w.clock.now)

        turn = asyncio.get_running_loop().create_task(w.turn(
            _assistant_tool(*_named(1)), _assistant_tool(*_named(1)), mark,
            _result("The answer.")))
        await w.settle()
        assert read == [1000.0], "reading the agent's output waited for Discord"
        assert w.answers == []
        await w.advance(3)
        assert w.answers == [(1003.0, "The answer.")]
        await turn

    _in_world(ags, scenario)


def test_final_edit_fails_with_500_then_a_restart_sends_the_stored_state_once(ags):
    async def scenario(w):
        w.edit_answer = lambda: (500, None)
        turn = asyncio.get_running_loop().create_task(w.turn(
            _assistant_tool(*_named(1)), w.checklist(THREE), _result()))
        await w.settle()
        await w.advance(3)
        await turn
        stored = w.edits[-1]
        assert w.head() == "**Finished with 2 items open**\n-# 1 of 3 done, 0 s"
        assert [r["status"] for r in await w.rows()] == ["open"]

        for card in list(w.ags.live_turn_cards):       # the process goes away
            if card.worker:
                card.worker.cancel()
        w.ags.live_turn_cards.clear()
        w.posts.clear()
        w.edits.clear()
        w.edit_answer = lambda: (200, None)
        assert await w.ags.recover_open_turn_cards() == 1
        await w.advance(600)
        assert w.posts == [] and w.edits == [stored]
        assert [r["status"] for r in await w.rows()] == ["closed"]

    _in_world(ags, scenario)


def test_restart_does_not_wait_for_discord_and_tries_again_in_the_background(ags):
    async def scenario(w):
        state = turn_card.TurnCardState(
            turn_id="t-old", agent="main", channel_id=CHANNEL, message_id="m1",
            step_count=3, started_at=900.0)
        await w.ags.persist_turn_card(state, "open")
        w.edit_answer = lambda: (500, None) if len(w.edits) < 3 else (200, None)
        await w.ags.recover_open_turn_cards()
        assert w.edits == [], "the start waited for Discord"
        await w.advance(600)
        assert len(w.edits) == 3 and w.posts == []
        assert w.head() == "**Stopped**\n-# A restart stopped it, 3 steps"
        assert [r["status"] for r in await w.rows()] == ["closed"]

    _in_world(ags, scenario)


def test_old_closed_rows_are_deleted_at_the_start(ags):
    async def scenario(w):
        for tid, status in (("old", "closed"), ("new", "closed"), ("waiting", "open")):
            await w.ags.persist_turn_card(turn_card.TurnCardState(
                turn_id=tid, agent="main", channel_id=CHANNEL), status)
        await w.ags.db.execute(
            "UPDATE turn_cards SET updated_at = ? WHERE turn_id != 'new'",
            (time.time() - 8 * 24 * 3600,))
        await w.ags.recover_open_turn_cards()
        left = await w.ags.db.execute_fetchall("SELECT turn_id FROM turn_cards ORDER BY 1")
        # An open row with no message id is closed now, and deleted a week later.
        assert [r[0] for r in left] == ["new", "waiting"]

    _in_world(ags, scenario)


# -- true last states -------------------------------------------------------

def _end_process(w, how):
    """Steps that make the process end without a result."""
    async def restart():
        w.ags.shutting_down = True

    return [restart] if how == "restart" else []


@pytest.mark.parametrize("how,why", [
    ("restart", "A restart stopped it"), ("ended", "It ended unexpectedly")])
def test_a_turn_that_was_cut_off_is_stopped_never_finished(ags, how, why):
    async def scenario(w):
        await w.turn(_assistant_tool(*_named(1)), w.checklist(THREE), *_end_process(w, how))
        await w.settle()
        assert w.head() == f"**Stopped: Plan the dinners**\n-# {why}, 1 of 3 done"
        w.ags.shutting_down = False
        w.posts.clear()
        w.edits.clear()
        await w.turn(_assistant_tool(*_named(3)), *_end_process(w, how))
        await w.settle()
        assert w.head() == f"**Stopped**\n-# {why}, 3 steps"

    _in_world(ags, scenario)


def test_shutdown_cancelling_a_turn_says_a_restart_stopped_it(ags):
    async def scenario(w):
        turn = asyncio.get_running_loop().create_task(w.turn(
            _assistant_tool(*_named(1)), w.checklist(THREE), HANG))
        await w.settle()
        w.ags.STATE.closing = True
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
        await w.ags.shutdown_turn_cards()
        assert w.head() == "**Stopped: Plan the dinners**\n-# A restart stopped it, 1 of 3 done"
        assert [r["status"] for r in await w.rows()] == ["closed"]

    _in_world(ags, scenario)


@pytest.mark.parametrize("error", [
    RuntimeError("broken pipe"), asyncio.TimeoutError(), "cancelled", "raises", "follow-on"])
def test_every_way_out_of_a_turn_closes_the_card(ags, error, monkeypatch):
    async def scenario(w):
        batch = w.batch()
        steps = [_assistant_tool(*_named(3))]
        if isinstance(error, BaseException):
            await w.turn(*steps, error)
        elif error == "cancelled":
            turn = asyncio.get_running_loop().create_task(w.turn(*steps, HANG))
            await w.settle()
            turn.cancel()
            with pytest.raises(asyncio.CancelledError):
                await turn
        elif error == "raises":        # the read itself raises, past read_events
            async def read(shard, channel_id, message_ids=None):
                card = w.ags.make_turn_card(shard, channel_id, batch.turn_id)
                for _ in range(3):
                    await card.on_tool_call("Reading a file")
                raise RuntimeError("boom")

            w.ags.read_agent_response = read
            with pytest.raises(RuntimeError):
                await w.turn(batch=batch)
        else:                          # a follow-on turn that stops starting
            monkeypatch.setattr(turn_loop, "STEER_FOLLOWON_TIMEOUT_S", 0.001)
            batch = w.batch(origin="followon")
            w.ags.agent_processes["main"] = _FakeProc([])
            w.ags.agent_processes["main"].stdout = _Script([*steps, HANG])
            await turn_loop.run_turn(w.ags.STATE, "main", batch, write=False)
            assert batch.timed_out
        await w.advance(10)
        assert w.head() == "**Stopped**\n-# It ended unexpectedly, 3 steps"
        assert w.ags.turn_cards_by_id == {} and w.ags.active_turn_cards == {}
        assert all(c.finalized for c in w.ags.live_turn_cards)

    _in_world(ags, scenario)


def test_a_killed_follow_on_turn_closes_its_card(ags):
    async def scenario(w):
        w.ags.agent_processes["main"] = _FakeProc([])
        w.ags.agent_processes["main"].stdout = _Script([_assistant_tool(*_named(3))])
        await turn_loop.run_turn(w.ags.STATE, "main", w.batch(origin="self"), write=False)
        await w.settle()
        assert w.head() == "**Stopped**\n-# It ended unexpectedly, 3 steps"

    _in_world(ags, scenario)


def test_an_errored_result_is_not_shown_as_done(ags):
    async def scenario(w):
        errored = json.dumps({"type": "result", "is_error": True, "result": "x"}).encode() + b"\n"
        await w.turn(_assistant_tool(*_named(1)), errored)
        await w.settle()
        assert w.head() == "**Stopped**\n-# It ended unexpectedly, 1 step"

    _in_world(ags, scenario)


@pytest.mark.parametrize("who,why", [("Alex", "Alex stopped it"), ("", "Stopped by request")])
def test_stop_button_names_who_pressed_it(ags, who, why):
    async def scenario(w):
        batch = w.batch()

        async def press():
            await w.settle()
            response = await w.ags.handle_turn_card_stop(
                _Request({"turn_id": batch.turn_id, "user_name": who}))
            assert json.loads(response.body)["outcome"] == "stopped"

        await w.turn(_assistant_tool(*_named(1)), w.checklist(THREE), press, batch=batch)
        await w.settle()
        assert w.head() == f"**Stopped: Plan the dinners**\n-# {why}, 1 of 3 done"

    _in_world(ags, scenario)


def test_a_stop_that_did_not_happen_leaves_no_mark(ags):
    async def scenario(w):
        batch = w.batch()

        async def nothing_to_stop(shard):
            return False

        w.ags.interrupt_agent = nothing_to_stop

        async def press():
            response = await w.ags.handle_turn_card_stop(
                _Request({"turn_id": batch.turn_id, "user_name": "Alex"}))
            assert json.loads(response.body)["stopped"] is False
            assert w.ags.turn_cards_by_id[batch.turn_id].state.stopped_by == ""

        await w.turn(_assistant_tool(*_named(1)), w.checklist(THREE), press,
                     w.checklist({"done": [2, 3]}), _result(), batch=batch)
        await w.settle()
        assert w.head() == "**Done: Plan the dinners**\n-# 3 of 3 done, 0 s"

    _in_world(ags, scenario)


def test_interrupt_without_a_name_says_by_request(ags):
    async def scenario(w):
        async def interrupt():
            assert await w.ags.interrupt_agent("main")

        await w.turn(_assistant_tool(*_named(3)), interrupt)
        await w.settle()
        assert w.head() == "**Stopped**\n-# Stopped by request, 3 steps"

    _in_world(ags, scenario)


@pytest.mark.parametrize("author,why", [
    ("Alex", "Alex stopped it"), ("interrupt", "Stopped by request")])
def test_interrupt_with_a_message_names_its_author(ags, author, why):
    async def scenario(w):
        tasks = []

        async def interrupt():
            tasks.append(asyncio.get_running_loop().create_task(turn_loop.interrupt_with_message(
                w.ags.STATE, "main", "do this instead", CHANNEL, author)))
            await w.settle()

        ack = json.dumps({"type": "control_response", "response": {
            "request_id": "int-main-1", "subtype": "success"}}).encode() + b"\n"
        aborted = json.dumps({"type": "result", "terminal_reason": "aborted_tools",
                              "is_error": True}).encode() + b"\n"
        await w.turn(_assistant_tool(*_named(3)), interrupt, ack, aborted)
        await w.settle()
        assert (await tasks[0])["mode"] == "control"
        assert w.head() == f"**Stopped**\n-# {why}, 3 steps"

    _in_world(ags, scenario)


def test_a_turn_ending_with_an_ask_open_stays_blue(ags):
    async def scenario(w):
        await w.turn(_ask(), _tool_result("toolu_1", '{"status": "posted", "ask_id": "a1"}'),
                     w.checklist(THREE), _result())
        await w.settle()
        card = w.card()
        assert card["accent_color"] == turn_card.ACCENT_ASK
        assert w.head() == ("**Plan the dinners**\n"
                            "-# Asked you a question. The work goes on when you answer.")
        text = json.dumps(card)
        assert "Friday or Sunday?" in text and "-# Asked <t:" not in text
        assert "kcard:stop" not in text

    _in_world(ags, scenario)


@pytest.mark.parametrize("body,is_error", [
    ('{"status": "error", "error": "no route"}', False), ("bad arguments", True)])
def test_a_refused_ask_leaves_no_question_open(ags, body, is_error):
    async def scenario(w):
        await w.turn(_ask(), _tool_result("toolu_1", body, is_error), _result())
        await w.settle()
        assert w.head() == "**Done**\n-# 0 steps, 0 s"

    _in_world(ags, scenario)


def test_ask_user_keeps_waiting_for_your_answer(ags):
    async def scenario(w):
        seen = []

        async def look():
            await w.settle()
            seen.append(w.head())
            seen.append(json.dumps(w.card()))

        await w.turn(_ask(name="mcp__karakos-tools__ask_user"), look, _result())
        await w.settle()
        assert seen[0] == "**Waiting for you**\n-# Waiting for your answer"
        assert "-# Asked <t:1000:R>" in seen[1]
        assert w.head() == "**Done**\n-# 0 steps, 0 s"

    _in_world(ags, scenario)


# -- what is on the card ------------------------------------------------------

def test_a_token_in_a_command_is_on_neither_the_card_nor_the_table(ags):
    async def scenario(w):
        command = f"curl -H 'Authorization: Bearer {FAKE_TOKEN}' https://example.com"
        await w.turn(
            _assistant_tool(("Bash", {"command": command})),
            _assistant_tool(("Bash", {"command": command, "description": f"Send {FAKE_TOKEN}"})),
            w.checklist({"title": f"Use {FAKE_TOKEN}", "steps": [FAKE_TOKEN, "two"],
                         "start": 1, "note": FAKE_TOKEN}),
            _ask(), _result())
        await w.settle()
        cards = json.dumps(w.posts + w.edits)
        table = "".join(r["state_json"] for r in await w.rows())
        assert table and FAKE_TOKEN not in cards and FAKE_TOKEN not in table
        assert "curl" not in cards and "curl" not in table
        assert "[redacted]" in table

    _in_world(ags, scenario)


def test_a_checklist_update_as_the_first_tool_makes_one_post_with_the_list(ags):
    async def scenario(w):
        call = ("mcp__karakos-tools__checklist", {"title": "Plan the dinners"})
        seen = []

        async def look():
            await w.settle()
            seen.extend(w.posts)

        await w.turn(_assistant_tool(call), w.checklist(THREE), look, _result())
        await w.settle()
        assert len(w.posts) == 1 and len(seen) == 1
        assert "☑ Read" in json.dumps(seen[0], ensure_ascii=False)
        state = json.loads((await w.rows())[0]["state_json"])
        assert (state["step_count"], state["last_step"]) == (0, "")
        assert [i["detail"] for i in state["items"]] == ["", "", ""]

    _in_world(ags, scenario)


def test_a_checklist_update_with_no_card_is_ignored(ags):
    async def scenario(w):
        w.ags.agent_config = {"main": {"model": "sonnet", "tool_streaming": False}}
        await w.turn(w.checklist(THREE, expect="ignored"), _result())
        assert w.posts == [] and w.ags.turn_cards_by_id == {}

    _in_world(ags, scenario)


def test_each_card_request_has_a_10_second_limit(ags):
    seen = []

    class Session:
        def _call(self, url, **kw):
            seen.append(kw["timeout"].total)

            @contextlib.asynccontextmanager
            async def response():
                async def text():
                    return '{"id": "m1"}'
                yield SimpleNamespace(status=200, text=text, headers={})

            return response()

        post = patch = _call

    ags.http_session = Session()
    payload = turn_card.render(turn_card.TurnCardState(turn_id="t"), now=0.0)

    async def run():
        assert await ags.post_discord_card("main", CHANNEL, payload) == ("m1", 200, None)
        assert await ags.edit_discord_card("main", CHANNEL, "m1", payload) == (200, None)

    asyncio.run(run())
    assert seen == [10, 10]


def test_a_stop_while_the_card_is_closing_does_not_discard_the_next_answer(ags):
    async def scenario(w):
        w.edit_answer = lambda: asyncio.Event().wait()
        first = asyncio.get_running_loop().create_task(
            w.turn(_assistant_tool(*_named(1)), _result("first answer")))
        await w.settle()
        assert await w.ags.interrupt_agent("main")     # the result is already read
        await w.advance(3)
        await first
        await w.turn(_result("second answer"))
        assert [a[1] for a in w.answers] == ["first answer", "second answer"]

    _in_world(ags, scenario)
