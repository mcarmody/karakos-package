"""Regression tests for round-two setup review fixes (items 1-9)."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import outbox as outbox_lib  # noqa: E402
import persona_files as pf  # noqa: E402
import prompt_compose  # noqa: E402
import settings_schema as schema  # noqa: E402
from setup_server import app as setup_app  # noqa: E402


BASE_ANSWERS = {
    "system_name": "Hearth",
    "owner_name": "Maya",
    "discord_bot_token": "example-token",
    "discord_bot_id": "1000000000000001",
    "discord_server_id": "1000000000000002",
    "channel_general": "1000000000000003",
    "channel_signals": "1000000000000004",
    "owner_discord_id": "1000000000000005",
}


def _load_agent_server(ws: Path):
    spec = importlib.util.spec_from_file_location("agent_server_fixes_test", ROOT / "bin" / "agent-server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "lib"))
    spec.loader.exec_module(mod)
    mod.WORKSPACE_ROOT = ws
    mod.CHANNELS_CONFIG_PATH = ws / "config" / "channels.json"
    return mod


def _init_ws(ws: Path, with_persona: bool = True, with_marker: bool = False):
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "data").mkdir(parents=True, exist_ok=True)
    (ws / "agents" / "hearth" / "persona").mkdir(parents=True, exist_ok=True)
    (ws / "agents" / "hearth" / "onboarding.md").write_text("ONBOARD {{AGENT_NAME}} for {{OWNER_NAME}}\n")
    (ws / "config" / "channels.json").write_text(json.dumps({"channels": {"general": {"id": "1000000000000003"}}}))
    if with_persona:
        (ws / "agents" / "hearth" / "persona" / "identity.md").write_text("Owner: Maya\n")
    if with_marker:
        (ws / "agents" / "hearth" / "persona" / ".first-message-pending").write_text("pending\n")
    subprocess.run(
        [sys.executable, str(ROOT / "lib" / "registry.py"), "init",
         "--workspace", str(ws), "--primary-id", "hearth", "--primary-name", "Hearth",
         "--monitor-id", "monitor", "--monitor-name", "Monitor",
         "--monitor-template", "agents/templates/monitor.md", "--channel", "general"],
        check=True,
    )


def _create_queue_table_sql() -> str:
    return """CREATE TABLE message_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT, channel TEXT, channel_id TEXT, server TEXT,
        author TEXT, author_id TEXT, is_bot INTEGER, content TEXT,
        message_id TEXT UNIQUE, mentions_agent INTEGER,
        processed INTEGER DEFAULT 0,
        response TEXT,
        discord_response_id TEXT,
        processed_at TIMESTAMP,
        claimed_by TEXT
    )"""


# --------------------------------------------------------- item 1 ----------

def test_item1_failed_greeting_not_recorded(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=True)
    mod = _load_agent_server(tmp_path)
    mod.AGENT_TOKENS = {"hearth": "example-token"}

    async def fake_direct(agent, token, channel_id, content, reply_to=None, flags=0, embeds=None):
        return "999"

    monkeypatch.setattr(mod, "_post_direct", fake_direct)

    async def _run():
        # GENERIC_TURN_ERROR must never be recorded as greeting.
        await mod.post_to_discord(
            "hearth", "1000000000000003", mod.GENERIC_TURN_ERROR,
            dead_letter=False, queue_message_id="first-greeting-hearth",
        )
        # Crash notice must never be recorded as greeting.
        await mod.post_to_discord(
            "hearth", "1000000000000003", "⚠️ hearth crashed while processing message from system",
            dead_letter=False, queue_message_id="first-greeting-hearth",
        )
        # post_guard-rejected reply (PASS) must never be recorded as greeting.
        await mod.post_to_discord(
            "hearth", "1000000000000003", "PASS",
            dead_letter=False, queue_message_id="first-greeting-hearth",
        )

    asyncio.run(_run())
    assert mod.first_message_marker_path("hearth").exists()
    assert not mod.read_first_greeting().get("text")


# --------------------------------------------------------- item 2 ----------

def test_item2_requeue_failed_greeting_once_per_start(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=True)
    monkeypatch.setenv("DISCORD_BOT_TOKEN_PRIMARY", "example-token")
    mod = _load_agent_server(tmp_path)
    mod.effective_specs = lambda: [SimpleNamespace(id="hearth", agent="hearth", role="primary")]
    mod.get_agent_token = lambda shard: "example-token"

    async def _run():
        mod.db = await aiosqlite.connect(str(tmp_path / "data" / "queue.db"))
        mod.db.row_factory = aiosqlite.Row
        await mod.db.execute(_create_queue_table_sql())
        await mod.db.execute(
            """INSERT INTO message_queue
               (agent, channel, channel_id, server, author, author_id, is_bot, content,
                message_id, mentions_agent, processed, response, discord_response_id,
                processed_at, claimed_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("hearth", "general", "1000000000000003", "local", "system", "0", 1,
             "prompt", "first-greeting-hearth", 1, mod.STATUS_CRASHED,
             mod.GENERIC_TURN_ERROR, "888", "2026-01-01 00:00:00", "hearth"),
        )
        await mod.db.commit()

        first = await mod.maybe_send_first_greeting()
        async with mod.db.execute(
            "SELECT processed, response, discord_response_id, processed_at, claimed_by "
            "FROM message_queue WHERE message_id = 'first-greeting-hearth'"
        ) as cur:
            row = dict(await cur.fetchone())

        # Simulate it crashing again in the same server start.
        await mod.db.execute(
            "UPDATE message_queue SET processed = ? WHERE message_id = 'first-greeting-hearth'",
            (mod.STATUS_CRASHED,),
        )
        await mod.db.commit()
        second = await mod.maybe_send_first_greeting()
        await mod.db.close()
        return first, row, second

    first, row, second = asyncio.run(_run())
    assert first is True
    assert row["processed"] == mod.STATUS_QUEUED
    assert row["response"] is None
    assert row["discord_response_id"] is None
    assert row["processed_at"] is None
    assert row["claimed_by"] is None
    assert second is False


# --------------------------------------------------------- item 3 ----------

def test_item3_outbox_prevents_duplicate_greeting(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=True)
    monkeypatch.setenv("DISCORD_BOT_TOKEN_PRIMARY", "example-token")
    mod = _load_agent_server(tmp_path)
    mod.effective_specs = lambda: [SimpleNamespace(id="hearth", agent="hearth", role="primary")]
    mod.get_agent_token = lambda shard: "example-token"

    conn = outbox_lib.open_store(tmp_path / "outbox.db")
    mod._outbox_store = lambda: conn

    posts = []

    async def fake_post(agent, channel_id, content, dead_letter=False, queue_message_id=None):
        posts.append((agent, channel_id, content, queue_message_id))
        return "777"

    monkeypatch.setattr(mod, "post_to_discord", fake_post)
    mod.record_first_greeting("hearth", "Hello Maya!", delivered=False)

    # Case A: outbox row still pending -> do nothing, marker stays.
    rid, _ = outbox_lib.enqueue(
        conn, "hearth", "1000000000000003", "Hello Maya!",
        claimed=False, now=1.0, content_sha="abc", queue_message_id="first-greeting-hearth",
    )
    assert asyncio.run(mod.maybe_send_first_greeting()) is False
    assert posts == []
    assert mod.first_message_marker_path("hearth").exists()

    # Case B: outbox row delivered -> record delivered, remove marker, no repost.
    conn.execute("UPDATE outbox SET status='delivered' WHERE id=?", (rid,))
    conn.commit()
    assert asyncio.run(mod.maybe_send_first_greeting()) is False
    assert posts == []
    assert mod.read_first_greeting().get("delivered") is True
    assert not mod.first_message_marker_path("hearth").exists()

    # Case C: outbox row dead -> repost once.
    mod.first_message_marker_path("hearth").write_text("pending\n")
    mod.record_first_greeting("hearth", "Hello Maya!", delivered=False)
    conn.execute("UPDATE outbox SET status='dead' WHERE id=?", (rid,))
    conn.commit()
    assert asyncio.run(mod.maybe_send_first_greeting()) is True
    assert len(posts) == 1
    assert mod.read_first_greeting().get("delivered") is True
    assert not mod.first_message_marker_path("hearth").exists()
    conn.close()


# --------------------------------------------------------- items 4, 5, 6 ---

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_item4_5_6_setup_sh_twice_with_extra_agent_and_unreachable_discord(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    for rel in ("setup.sh", "bin", "lib", "agents", "config", "system"):
        src = ROOT / rel
        dst = ws / rel
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    # Stub native-install.sh (systemd session step).
    (ws / "bin" / "native-install.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    os.chmod(ws / "bin" / "native-install.sh", 0o755)

    dash_port = _free_port()
    agent_port = _free_port()
    answers = {
        **BASE_ANSWERS,
        "dashboard_port": dash_port,
        "agent_server_port": agent_port,
        "discord_bot_token": "invalid-unreachable-token",
        "extra_agents": [
            {"name": "Ledger", "job": "Keep the books.", "voice": "dry"},
        ],
    }
    answers_file = tmp_path / "answers.json"
    answers_file.write_text(json.dumps(answers))

    # Point Discord API to a closed local port so channel creation fails fast.
    home_dir = tmp_path / "home"
    (home_dir / ".claude").mkdir(parents=True)
    (home_dir / ".claude.json").write_text("{}")

    env = dict(
        os.environ,
        HOME=str(home_dir),
        KARAKOS_NATIVE="1",
        AGENT_SERVER_PORT=str(agent_port),
    )

    def _run_setup():
        return subprocess.run(
            ["bash", str(ws / "setup.sh"), "--native", "--answers", str(answers_file)],
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
        )

    res1 = _run_setup()
    assert res1.returncode == 0, res1.stderr + res1.stdout

    # Item 5: rules.md written even though change_rule was omitted.
    rules_md = ws / "agents" / "hearth" / "persona" / "rules.md"
    assert rules_md.exists(), "rules.md missing when change_rule omitted"
    assert "Ask the owner first" in rules_md.read_text(encoding="utf-8")

    # Item 4: first install creates marker.
    marker = ws / "agents" / "hearth" / "persona" / ".first-message-pending"
    assert marker.exists(), "marker missing after first install"

    # Item 6: one plain failure sentence and no agents/ledger folder.
    fail_file = ws / "config" / "extra-agent-failures.json"
    assert fail_file.exists(), "expected extra-agent-failures.json"
    failures = json.loads(fail_file.read_text(encoding="utf-8"))
    assert failures == [
        "Ledger was not made, because its Discord channel could not be created. "
        "Ask your assistant to add it later."
    ]
    assert not (ws / "agents" / "ledger").exists(), "agents/ledger should not exist after failed channel creation"

    # Simulate greeting already delivered, then re-run setup on existing install.
    marker.unlink()
    res2 = _run_setup()
    assert res2.returncode == 0, res2.stderr + res2.stdout
    assert not marker.exists(), "re-running setup on existing install must not recreate greeting marker"


def test_item5_persona_files_cli_loads_defaults(tmp_path):
    answers_file = tmp_path / "answers.json"
    answers_file.write_text(json.dumps(BASE_ANSWERS))
    res = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "persona_files.py"), str(answers_file),
         "--workspace", str(tmp_path), "--agent", "hearth"],
        capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    rules_md = tmp_path / "agents" / "hearth" / "persona" / "rules.md"
    assert rules_md.exists()
    assert "Ask the owner first" in rules_md.read_text(encoding="utf-8")


def test_item6_create_agent_cleans_up_new_dir_on_registration_failure(tmp_path):
    _init_ws(tmp_path, with_persona=False, with_marker=False)
    (tmp_path / "agents" / "templates").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "templates" / "custom.md").write_text(
        (ROOT / "agents" / "templates" / "custom.md").read_text()
    )
    # Break agents.yaml so write_agent fails.
    (tmp_path / "config" / "agents.yaml").write_text(":::invalid yaml:::\n")
    env = dict(os.environ, WORKSPACE_ROOT=str(tmp_path))
    res = subprocess.run(
        ["bash", str(ROOT / "bin" / "create-agent.sh"),
         "--template", "custom", "--job", "Test job", "newone"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode != 0
    assert not (tmp_path / "agents" / "newone").exists()

    # Pre-existing directory must NOT be deleted when registration fails.
    existing = tmp_path / "agents" / "kept"
    existing.mkdir(parents=True)
    (existing / "keep.txt").write_text("keep")
    res2 = subprocess.run(
        ["bash", str(ROOT / "bin" / "create-agent.sh"),
         "--template", "custom", "--job", "Test job", "kept"],
        env=env, capture_output=True, text=True,
    )
    assert res2.returncode != 0
    assert (existing / "keep.txt").exists()


# --------------------------------------------------------- item 7 ----------

def test_item7_voice_descriptions_shared_in_settings_schema(tmp_path):
    assert hasattr(schema, "VOICE_DESCRIPTIONS")
    assert pf.VOICE_DESCRIPTIONS is schema.VOICE_DESCRIPTIONS
    assert schema.VOICE_DESCRIPTIONS["warm"] == "Warm: friendly, still brief."

    _init_ws(tmp_path, with_persona=False, with_marker=False)
    (tmp_path / "agents" / "templates").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "templates" / "custom.md").write_text(
        (ROOT / "agents" / "templates" / "custom.md").read_text()
    )
    env = dict(os.environ, WORKSPACE_ROOT=str(tmp_path))
    res = subprocess.run(
        ["bash", str(ROOT / "bin" / "create-agent.sh"),
         "--template", "custom", "--display-name", "Ledger",
         "--job", "Keep the books.", "--voice", "warm", "ledger"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    prompt = (tmp_path / "agents" / "ledger" / "SYSTEM_PROMPT.md").read_text()
    assert "Voice: Warm: friendly, still brief." in prompt


# --------------------------------------------------------- item 8 ----------

def test_item8_owner_text_placeholders_not_expanded_by_compose(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=False, with_marker=False)
    monkeypatch.setenv("OWNER_NAME", "Maya")
    monkeypatch.setenv("SYSTEM_NAME", "Hearth")
    (tmp_path / "agents" / "templates").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "templates" / "custom.md").write_text(
        (ROOT / "agents" / "templates" / "custom.md").read_text()
    )
    owner_job = "Explain {{OWNER_NAME}} and {{AGENT_NAME}} literally."
    env = dict(os.environ, WORKSPACE_ROOT=str(tmp_path))
    res = subprocess.run(
        ["bash", str(ROOT / "bin" / "create-agent.sh"),
         "--template", "custom", "--display-name", "Ledger",
         "--job", owner_job, "--voice", "dry", "ledger"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr

    composed = prompt_compose.compose_system_prompt(tmp_path, "ledger")
    assert owner_job in composed
    assert "working for Maya." in composed


# --------------------------------------------------------- item 9 ----------

def test_item9_port_is_taken_live_listener_and_reuseaddr():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert setup_app.port_is_taken(port) is True
        # Open and close a client connection so TIME_WAIT exists after close.
        cli = socket.create_connection(("127.0.0.1", port))
        accepted, _ = srv.accept()
        accepted.close()
        cli.close()
    finally:
        srv.close()
    assert setup_app.port_is_taken(port) is False
