"""Tests for lib/turn_card.py, checklist tool, relay Stop button, and restart recovery."""

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PACKAGE_ROOT / "lib"))
sys.path.insert(0, str(PACKAGE_ROOT))

import turn_card  # noqa: E402
import turn_loop  # noqa: E402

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
                    {"type": 10, "content": "-# Started 2 minutes ago"},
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
                    {"type": 10, "content": "-# Started a minute ago"},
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
                    {"type": 10, "content": "-# Asked a minute ago"},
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
# Timing with fake clock: throttle, immediate final, 429 retry_after
# ---------------------------------------------------------------------------

def test_timing_many_calls_one_edit_in_5s_and_immediate_final():
    async def run():
        clock = {"now": 100.0}
        posts = []
        edits = []
        sleeps = []

        async def post_fn(cid, payload):
            posts.append((clock["now"], cid, payload))
            return "msg-1", 200, None

        async def edit_fn(cid, mid, payload):
            edits.append((clock["now"], cid, mid, payload))
            return 200, None

        async def sleep_fn(delay):
            sleeps.append(delay)
            clock["now"] += delay

        ctrl = turn_card.TurnCardController(
            "t-time", "main", CHANNEL,
            post_fn=post_fn, edit_fn=edit_fn,
            clock=lambda: clock["now"],
            wall_clock=lambda: clock["now"],
            sleep_fn=sleep_fn,
            min_interval=5.0,
        )

        # First call posts immediately.
        await ctrl.on_tool_call("step 1")
        assert len(posts) == 1
        assert len(edits) == 0

        # Many calls inside 5 seconds schedule ONE coalesced edit.
        for i in range(2, 10):
            clock["now"] = 100.0 + (i - 1) * 0.2
            await ctrl.on_tool_call(f"step {i}")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(edits) == 1
        assert "step 9" in json.dumps(edits[0][3])
        assert edits[0][0] >= 105.0

        # Final edit is immediate even if inside the 5s window.
        clock["now"] = 106.0
        await ctrl.finalize("done")
        assert len(edits) == 2
        assert edits[1][0] == 106.0
        assert "**Done**" in edits[1][3]["components"][0]["components"][0]["content"]

    asyncio.run(run())


def test_timing_429_delays_and_loses_nothing():
    async def run():
        clock = {"now": 100.0}
        edits = []
        sleeps = []
        attempts = {"n": 0}

        async def post_fn(cid, payload):
            return "msg-429", 200, None

        async def edit_fn(cid, mid, payload):
            attempts["n"] += 1
            edits.append((clock["now"], attempts["n"], json.dumps(payload)))
            if attempts["n"] == 1:
                return 429, 2.5
            return 200, None

        async def sleep_fn(delay):
            sleeps.append(delay)
            clock["now"] += delay

        ctrl = turn_card.TurnCardController(
            "t-429", "main", CHANNEL,
            post_fn=post_fn, edit_fn=edit_fn,
            clock=lambda: clock["now"],
            wall_clock=lambda: clock["now"],
            sleep_fn=sleep_fn,
            min_interval=5.0,
        )

        await ctrl.on_tool_call("first")
        clock["now"] = 106.0
        await ctrl.on_tool_call("second-update")
        # First edit hit 429 with retry_after=2.5, so delayed retry runs and delivers "second-update".
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert sleeps == [2.5]
        assert len(edits) == 2
        assert "second-update" in edits[1][2]
        assert edits[1][0] == pytest.approx(108.5)

    asyncio.run(run())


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
            assert posted == []
            assert len(edited) == 1
            assert edited[0][2] == "msg-open-1"
            assert "Finished with one item open" in edited[0][3]["components"][0]["components"][0]["content"]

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
