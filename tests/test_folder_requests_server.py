"""Folder requests through the real agent server: the tool from a running turn, the
card, the wake (also after a restart) and bin/vm/guest-folders.sh."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness import DEFAULT_TOKEN, Harness

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import folder_requests as fr  # noqa: E402

SCRIPT = ROOT / "bin" / "vm" / "guest-folders.sh"
OWNER = "1001"
CHANNEL = "5550001"
FOLDER = {"name": "Recipes", "mount": "Recipes", "level": "look", "under": "Documents",
          "since": "2026-12-19"}


def write_shared(workspace, folders=(FOLDER,)):
    (workspace / "data").mkdir(parents=True, exist_ok=True)
    (workspace / "data" / "shared-folders.json").write_text(json.dumps(
        {"kind": "vm", "computer": "Studio computer", "folders": list(folders)}))


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("OWNER_NAME", "Maya")
    write_shared(tmp_path)
    return tmp_path


def run(workspace, body):
    """Run `body(h)` against a started server whose owner is OWNER."""
    async def go():
        h = Harness(workspace, agents=["main", "garden"])
        async with h:
            h.module.OWNER_DISCORD_ID = OWNER
            await body(h)
        return h
    return asyncio.run(go())


ASK = {"tool": "request_folder", "args": {"reason": "To pick the best photos.",
                                           "folder": "Family photos"}}


async def turn(h, agent, mcp, *, author_id="2002", server="discord", tag="t"):
    """One turn in which the agent calls the tools in `mcp`; their results."""
    h.script(rules=[{"match": f"go-{tag}", "step": {"mcp": mcp, "text": "R={{mcp:0}}"}}])
    before = len(h.discord)
    resp = await h.client.post("/message", headers=h._headers(), json={
        "agent": agent, "content": f"go-{tag}", "channel": "general", "channel_id": CHANNEL,
        "server": server, "author": "someone", "author_id": author_id,
        "message_id": f"m-{agent}-{tag}"})
    assert resp.status == 202
    await h.wait_idle(agent, timeout=30)
    reply = next(m["content"] for m in h.discord[before:] if "R=" in m["content"])
    return json.loads(reply.split("R=", 1)[1])


def requests(h):
    return h._query("SELECT * FROM folder_requests ORDER BY created_at")


def wakes(h, agent="main"):
    return [r for r in h.queue_rows(agent) if r["message_id"].startswith("folder-")]


def card_words(payload):
    return "\n".join(c["content"] for c in payload["components"][0]["components"]
                     if c["type"] == 10)


def card_links(payload):
    return [b["url"] for c in payload["components"][0]["components"] if c["type"] == 1
            for b in c["components"]]


async def settle(h, request_id, state, **extra):
    resp = await h.client.post(f"/folders/requests/{request_id}/settle",
                               headers=h._headers(), json={"state": state, **extra})
    return resp.status


async def settled_cards(h, count):
    await h.wait_for(lambda: len(h.card_edits) >= count, timeout=10)


def folder_posts(h):
    return [p for p in h.card_posts if "folder" in json.dumps(p["payload"])
            and p["payload"].get("nonce", "").startswith("folder-")]


def test_the_tool_asks_from_the_turns_channel_and_posts_one_card(workspace):
    async def body(h):
        result = await turn(h, "main", [ASK])
        assert result["status"] == "asked"
        assert result["message"] == fr.ASKED
        row = requests(h)[0]
        assert (row["id"], row["agent"], row["channel"], row["channel_id"], row["state"]) == \
            (result["id"], "main", "general", CHANNEL, "pending")
        await h.wait_for(lambda: folder_posts(h), timeout=10)
        post = folder_posts(h)[0]
        assert post["channel_id"] == CHANNEL
        assert "main asks for a folder" in card_words(post["payload"])
        assert post["payload"]["allowed_mentions"] == {"parse": []}
        assert '"type": 2' not in json.dumps(post["payload"])

        again = await turn(h, "main", [ASK], tag="again")
        assert again["id"] == result["id"]
        listed = await turn(h, "main", [{"tool": "shared_folders", "args": {}}], tag="list")
        assert [p["id"] for p in listed["pending"]] == [result["id"]]
        assert [f["name"] for f in listed["folders"]] == ["Recipes"]
        assert len(folder_posts(h)) == 1

    run(workspace, body)


def test_only_the_owners_own_message_lifts_a_refusal(workspace):
    async def body(h):
        first = await turn(h, "main", [ASK])
        assert await settle(h, first["id"], "refused") == 200
        await h.wait_idle("main", timeout=30)

        other = await turn(h, "main", [ASK], tag="other")
        assert other["status"] == "refused" and "7 days" in other["error"]
        # The agent cannot say so itself: the server reads the turn.
        claim = {"tool": "request_folder",
                 "args": {**ASK["args"], "owner_turn": True, "author_id": OWNER}}
        assert (await turn(h, "main", [claim], tag="claim"))["status"] == "refused"
        # Nor does a row that a script inserted under the owner's id.
        local = await turn(h, "main", [ASK], author_id=OWNER, server="local", tag="local")
        assert local["status"] == "refused"
        owner = await turn(h, "main", [ASK], author_id=OWNER, tag="owner")
        assert owner["status"] == "asked"

    run(workspace, body)


def test_an_answer_wakes_the_agent_once_in_the_same_channel(workspace):
    async def body(h):
        asked = await turn(h, "main", [ASK])
        await h.wait_for(lambda: folder_posts(h), timeout=10)
        h.script()
        assert await settle(h, asked["id"], "refused") == 200
        assert await settle(h, asked["id"], "refused") == 409
        assert await settle(h, asked["id"], "failed") == 409
        assert await settle(h, "0000000000", "failed") == 404
        await h.client.get("/folders", headers=h._headers())
        await h.wait_idle("main", timeout=30)
        rows = wakes(h)
        assert len(rows) == 1
        row = rows[0]
        assert (row["channel"], row["channel_id"], row["is_bot"], row["author"]) == \
            ("general", CHANNEL, 1, "folders")
        assert "owner refused" in row["content"]
        assert any("owner refused" in text for text in h.sent_to("main"))
        await settled_cards(h, 1)
        edit = [e for e in h.card_edits if "Folder refused" in card_words(e["payload"])]
        assert len(edit) == 1
        assert edit[0]["message_id"] == requests(h)[0]["message_id"]
        assert "Maya refused it" in card_words(edit[0]["payload"])

    run(workspace, body)


def _sql(workspace, statement, params=()):
    conn = sqlite3.connect(str(workspace / "data" / "memory" / "agent-server.db"))
    with conn:
        conn.execute(statement, params)
    conn.close()


def test_the_wake_survives_a_restart_and_comes_once(workspace):
    ids = {}

    async def ask_both(h):
        ids["answered"] = (await turn(h, "main", [ASK]))["id"]
        other = {"tool": "request_folder", "args": {"reason": "Seed list."}}
        ids["old"] = (await turn(h, "garden", [other], tag="g"))["id"]
        await h.wait_for(lambda: len(folder_posts(h)) == 2, timeout=10)
        await h.wait_for(lambda: all(r["message_id"] for r in requests(h)), timeout=10)

    run(workspace, ask_both)
    # The server went down between the answer and the wake; the other request got old.
    _sql(workspace, "UPDATE folder_requests SET state = 'refused', settled_at = ? WHERE id = ?",
         (time.time(), ids["answered"]))
    _sql(workspace, "UPDATE folder_requests SET expires_at = ? WHERE id = ?",
         (time.time() - 1, ids["old"]))

    async def woken(h):
        await h.wait_idle("main", timeout=30)
        await h.wait_idle("garden", timeout=30)
        assert [r["message_id"] for r in wakes(h, "main")] == [f"folder-{ids['answered']}"]
        assert [r["message_id"] for r in wakes(h, "garden")] == [f"folder-{ids['old']}"]
        assert "nobody answered in 24 hours" in wakes(h, "garden")[0]["content"]

    async def first_start(h):
        await woken(h)
        await settled_cards(h, 2)
        words = " ".join(card_words(e["payload"]) for e in h.card_edits)
        assert "Folder refused" in words and "The folder request ended" in words
        assert folder_posts(h) == []

    run(workspace, first_start)

    async def second_start(h):
        await woken(h)
        await asyncio.sleep(0.2)
        assert h.card_edits == []

    run(workspace, second_start)


# -- bin/vm/guest-folders.sh --------------------------------------------------

def guest(h, app, *args, env=None):
    """Run the script as the app would, against the running server."""
    (app / "config").mkdir(parents=True, exist_ok=True)
    (app / "config" / ".env").write_text(
        f"AGENT_SERVER_TOKEN={DEFAULT_TOKEN}\nAGENT_SERVER_PORT={h.client.port}\n")
    return asyncio.to_thread(
        subprocess.run, ["bash", str(SCRIPT), *args], capture_output=True, text=True,
        timeout=60, env={**os.environ, "KARAKOS_APP_DIR": str(app), **(env or {})})


def test_the_script_lists_settles_and_keeps_the_token_off_the_command_line(workspace, tmp_path):
    app = tmp_path / "guest-app"
    shim = tmp_path / "shim"
    shim.mkdir()
    seen = tmp_path / "argv.log"
    (shim / "python3").write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{seen}"\nexec "{sys.executable}" "$@"\n')
    (shim / "python3").chmod(0o755)
    env = {"PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"}

    async def body(h):
        asked = await turn(h, "main", [ASK])
        listed = await guest(h, app, "requests", "--json", env=env)
        assert listed.returncode == 0, listed.stderr
        assert listed.stdout.count("\n") == 1 and len(listed.stdout.encode()) <= 32 * 1024
        data = json.loads(listed.stdout)
        assert data["stops"] == []
        (request,) = data["requests"]
        assert set(request) == {"id", "agent", "folder", "level", "reason", "asked_at",
                                "expires_at"}
        assert (request["id"], request["folder"], request["level"]) == \
            (asked["id"], "Family photos", "look")

        for bad in (("settle", "0000000000", "refused"), ("settle", "../x", "failed"),
                    ("stopped", "0000000000")):
            result = await guest(h, app, *bad, env=env)
            assert result.returncode == 3, (bad, result.stderr)
        for bad in ((), ("requests",), ("settle", asked["id"]),
                    ("settle", asked["id"], "expired"), ("settle", asked["id"], "allowed"),
                    ("settle", asked["id"], "allowed", "--name", "a", "--mount", "../a",
                     "--level", "look")):
            result = await guest(h, app, *bad, env=env)
            assert result.returncode == 1, (bad, result.stderr)
            assert DEFAULT_TOKEN not in result.stderr + result.stdout
        assert requests(h)[0]["state"] == "pending"

        done = await guest(h, app, "settle", asked["id"], "failed", env=env)
        assert done.returncode == 0, done.stderr
        again = await guest(h, app, "settle", asked["id"], "refused", env=env)
        assert again.returncode == 3
        assert requests(h)[0]["state"] == "failed"

    run(workspace, body)
    argv = seen.read_text()
    assert "settle" in argv, "the shim saw the calls"
    assert DEFAULT_TOKEN not in argv


def test_the_script_exits_1_without_a_server(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".env").write_text("AGENT_SERVER_TOKEN=t0ken-value\nAGENT_SERVER_PORT=9\n")
    result = subprocess.run(["bash", str(SCRIPT), "requests", "--json"], capture_output=True,
                            text=True, timeout=60,
                            env={**os.environ, "KARAKOS_APP_DIR": str(tmp_path)})
    assert result.returncode == 1 and result.stdout == ""
    assert "t0ken-value" not in result.stderr


def test_an_allowed_settled_by_hand_adds_no_folder(workspace, tmp_path):
    app = tmp_path / "guest-app"

    async def body(h):
        asked = await turn(h, "main", [ASK])
        result = await guest(h, app, "settle", asked["id"], "allowed", "--name",
                             "Family photos", "--mount", "Family-photos", "--level", "change")
        assert result.returncode == 0, result.stderr
        await h.wait_idle("main", timeout=30)
        assert fr.mount_path("Family-photos") in wakes(h)[0]["content"]
        listed = await turn(h, "main", [{"tool": "shared_folders", "args": {}}], tag="list")
        assert [f["mount"] for f in listed["folders"]] == ["Recipes"]
        page = await (await h.client.get("/folders", headers=h._headers())).json()
        assert [f["mount"] for f in page["folders"]] == ["Recipes"]
        assert page["requests"] == []

    run(workspace, body)


def test_stop_sharing_stays_until_the_folder_is_gone(workspace, tmp_path):
    app = tmp_path / "guest-app"

    async def body(h):
        headers = h._headers()

        async def page():
            return await (await h.client.get("/folders", headers=headers)).json()

        missing = await h.client.post("/folders/stops", headers=headers, json={"mount": "nope"})
        assert missing.status == 404
        odd = await h.client.post("/folders/stops", headers=headers, json={"mount": ["Recipes"]})
        assert odd.status == 404
        for _ in range(2):
            made = await h.client.post("/folders/stops", headers=headers,
                                       json={"mount": "Recipes"})
            assert made.status == 200
        listed = json.loads((await guest(h, app, "requests", "--json")).stdout)
        (stop,) = listed["stops"]
        assert stop["mount"] == "Recipes" and set(stop) == {"id", "mount"}
        assert (await page())["folders"][0]["stopping"] is True

        assert (await guest(h, app, "stopped", stop["id"])).returncode == 0
        assert (await guest(h, app, "stopped", stop["id"])).returncode == 3
        assert json.loads((await guest(h, app, "requests", "--json")).stdout)["stops"] == []
        assert (await page())["folders"][0]["stopping"] is True

        write_shared(workspace, folders=())
        assert (await page())["folders"] == []
        write_shared(workspace)
        assert (await page())["folders"][0]["stopping"] is False

    run(workspace, body)


def test_the_address_edits_the_waiting_card_and_goes_again(workspace, tmp_path):
    app = tmp_path / "guest-app"
    address = "https://approve.example"

    async def body(h):
        def edits():    # card_edits holds the turn cards' edits too
            return [e for e in h.card_edits
                    if "asks for a folder" in json.dumps(e["payload"])]

        await turn(h, "main", [ASK])
        await h.wait_for(lambda: folder_posts(h), timeout=10)
        assert card_links(folder_posts(h)[0]["payload"]) == []

        came = await guest(h, app, "address", address)
        assert came.returncode == 0, came.stderr
        await h.wait_for(lambda: len(edits()) >= 1, timeout=10)
        assert card_links(edits()[-1]["payload"]) == [address + "/"]

        for bad in ("http://approve.example", address + "/path", "https://user@approve.example",
                    "javascript:alert(1)"):
            result = await guest(h, app, "address", bad)
            assert result.returncode == 1, (bad, result.stderr)
        for body_sent in ({}, {"address": ""}, {"address": 7}, []):
            resp = await h.client.post("/folders/address", headers=h._headers(), json=body_sent)
            assert resp.status == 400, body_sent
        assert len(edits()) == 1

        went = await guest(h, app, "address", "none")
        assert went.returncode == 0, went.stderr
        await h.wait_for(lambda: len(edits()) >= 2, timeout=10)
        assert card_links(edits()[-1]["payload"]) == []
        assert len(folder_posts(h)) == 1

    run(workspace, body)


def test_the_routes_need_the_token_and_the_file(workspace):
    async def body(h):
        for method, path in (("get", "/folders"), ("get", "/folders/requests"),
                             ("post", "/folders/requests"), ("post", "/folders/stops"),
                             ("post", "/folders/requests/x/settle"),
                             ("post", "/folders/stops/x/done"), ("post", "/folders/address")):
            resp = await getattr(h.client, method)(path)
            assert resp.status == 401, path
        (workspace / "data" / "shared-folders.json").unlink()
        page = await (await h.client.get("/folders", headers=h._headers())).json()
        assert page == {"available": False, "computer": None, "folders": [], "requests": []}
        resp = await h.client.post("/folders/requests", headers=h._headers(),
                                   json={"agent": "main", "reason": "r"})
        assert (resp.status, (await resp.json())["error"]) == (409, fr.NOT_SHARING)

    run(workspace, body)


def test_the_card_and_the_list_use_the_agents_configured_name(workspace):
    async def go():
        h = Harness(workspace, agents={"main": {"name": "Aide"}})
        async with h:
            h.module.OWNER_DISCORD_ID = OWNER
            await turn(h, "main", [ASK])
            await h.wait_for(lambda: folder_posts(h), timeout=10)
            assert "Aide asks for a folder" in card_words(folder_posts(h)[0]["payload"])
            resp = await h.client.get("/folders/requests", headers=h._headers())
            assert [r["agent"] for r in (await resp.json())["requests"]] == ["Aide"]
    asyncio.run(go())
