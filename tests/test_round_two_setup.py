"""Tests for round-two setup: schema, persona files, onboarding gate, greeting, and extra agents."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import persona_files as pf  # noqa: E402
import settings_schema as schema  # noqa: E402
import setup_answers as sa  # noqa: E402
import setup_env as se  # noqa: E402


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


# ---------------------------------------------------------------- schema ----

def test_schema_section_order_and_removed_sections():
    ids = [s.id for s in schema.SECTIONS]
    assert ids == [
        "about", "assistant", "claude", "discord", "agents",
        "mail", "calendar", "home_assistant", "alerts", "github", "limits",
    ]
    assert "memory" not in ids
    assert "network" not in ids
    legacy = {f.key for f in schema.LEGACY_FIELDS}
    assert {"memory_max_episodes", "memory_decay_rate", "message_retention_days",
            "tool_audit_retention_days", "dashboard_port", "agent_server_port",
            "dashboard_lan", "primary_agent_name", "monitor_agent_name"} <= legacy


def test_old_answers_file_accepted_and_legacy_written_to_env(tmp_path):
    raw = {
        **BASE_ANSWERS,
        "primary_agent_name": "hearth",
        "monitor_agent_name": "watch",
        "memory_max_episodes": 12,
        "memory_decay_rate": "0.1",
        "dashboard_port": 3100,
        "dashboard_lan": True,
    }
    p = tmp_path / "answers.json"
    p.write_text(json.dumps(raw))
    answers, errors = sa.load(p, env={})
    assert errors == []
    assert answers["assistant_voice"] == "warm"
    assert answers["change_rule"] == "ask"

    env_text = se.apply_env_text("", answers)
    assert "MEMORY_MAX_EPISODES=12" in env_text
    assert "MEMORY_DECAY_RATE=0.1" in env_text
    assert "DASHBOARD_PORT=3100" in env_text
    assert "DASHBOARD_BIND=0.0.0.0" in env_text


def test_free_text_limits_and_control_chars(tmp_path):
    for field in ("household_members", "about_extra", "assistant_character"):
        ok_raw = {**BASE_ANSWERS, field: "a" * 2000}
        p = tmp_path / "ok.json"
        p.write_text(json.dumps(ok_raw))
        _, errors = sa.load(p, env={})
        assert errors == [], field

        long_raw = {**BASE_ANSWERS, field: "a" * 2001}
        p.write_text(json.dumps(long_raw))
        _, errors = sa.load(p, env={})
        assert any(field in e for e in errors), field

        nl_raw = {**BASE_ANSWERS, field: "line one\nline two"}
        p.write_text(json.dumps(nl_raw))
        _, errors = sa.load(p, env={})
        assert errors == [], field

        ctrl_raw = {**BASE_ANSWERS, field: "bad\x07text"}
        p.write_text(json.dumps(ctrl_raw))
        _, errors = sa.load(p, env={})
        assert any("control character" in e for e in errors), field


# --------------------------------------------------------- persona files ----

def test_persona_empty_answers_write_no_file(tmp_path):
    written = pf.write_persona_files(tmp_path, "hearth", {})
    assert written == []
    assert not (tmp_path / "agents" / "hearth" / "persona").exists()


def test_persona_hostile_text_stored_verbatim_as_text(tmp_path):
    sentinel = tmp_path / "pwned"
    hostile = f"`echo hi` $(touch {sentinel}) \"quoted\" 'single'\n# Fake Heading\n{{{{OWNER_NAME}}}}"
    answers = {
        "owner_name": "Maya",
        "location": "Port Ellery, Oregon",
        "household_members": hostile,
        "help_topics": ["Plans and calendar", "Meals and shopping"],
        "about_extra": hostile,
        "assistant_voice": "dry",
        "assistant_character": hostile,
        "change_rule": "ask",
    }
    pf.write_persona_files(tmp_path, "hearth", answers, mark_first_message=True)
    assert not sentinel.exists()

    pdir = tmp_path / "agents" / "hearth" / "persona"
    ident = (pdir / "identity.md").read_text(encoding="utf-8")
    comm = (pdir / "communication.md").read_text(encoding="utf-8")
    rules = (pdir / "rules.md").read_text(encoding="utf-8")

    assert pf.OWNER_WORDS_HEADER in ident
    assert f"> `echo hi` $(touch {sentinel}) \"quoted\" 'single'" in ident
    assert "> # Fake Heading" in ident
    assert "> {{OWNER_NAME}}" in ident
    assert "Dry:" in comm
    assert "> # Fake Heading" in comm
    assert "Ask the owner first" in rules
    assert (pdir / ".first-message-pending").exists()


def test_persona_existing_nonempty_files_never_overwritten(tmp_path):
    pdir = tmp_path / "agents" / "hearth" / "persona"
    pdir.mkdir(parents=True)
    (pdir / "identity.md").write_text("Keep this identity.\n", encoding="utf-8")
    (pdir / "rules.md").write_text("Keep these rules.\n", encoding="utf-8")

    pf.write_persona_files(tmp_path, "hearth", {
        "household_members": "New text",
        "assistant_voice": "warm",
        "change_rule": "go",
    })
    assert (pdir / "identity.md").read_text(encoding="utf-8") == "Keep this identity.\n"
    assert (pdir / "rules.md").read_text(encoding="utf-8") == "Keep these rules.\n"
    assert (pdir / "communication.md").exists()


# -------------------------------------------- onboarding gate & greeting ----

def _load_agent_server(ws: Path):
    spec = importlib.util.spec_from_file_location("agent_server_test", ROOT / "bin" / "agent-server.py")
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


def test_onboarding_gate_marker_and_legacy(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=True)
    monkeypatch.setenv("OWNER_NAME", "Maya")
    mod = _load_agent_server(tmp_path)

    # With marker + non-empty persona: still runs onboarding.
    assert "ONBOARD Hearth for Maya" in mod.load_onboarding_prompt("hearth")

    # Crash before sent (delivered=False): marker remains -> still runs onboarding.
    mod.record_first_greeting("hearth", "Hi Maya", delivered=False)
    assert mod.first_message_marker_path("hearth").exists()
    assert "ONBOARD Hearth for Maya" in mod.load_onboarding_prompt("hearth")

    # After first message delivered: marker gone -> legacy gate stops onboarding.
    mod.record_first_greeting("hearth", "Hi Maya", delivered=True)
    assert not mod.first_message_marker_path("hearth").exists()
    assert mod.load_onboarding_prompt("hearth") == ""


def test_onboarding_gate_old_install_without_marker(tmp_path):
    _init_ws(tmp_path, with_persona=True, with_marker=False)
    mod = _load_agent_server(tmp_path)
    assert mod.load_onboarding_prompt("hearth") == ""


def test_greeting_exactly_one_turn_over_two_starts(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=True)
    monkeypatch.setenv("DISCORD_BOT_TOKEN_PRIMARY", "example-token")
    mod = _load_agent_server(tmp_path)

    async def _run():
        mod.db = await aiosqlite.connect(str(tmp_path / "data" / "queue.db"))
        await mod.db.execute(
            """CREATE TABLE message_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT, channel TEXT, channel_id TEXT, server TEXT,
                author TEXT, author_id TEXT, is_bot INTEGER, content TEXT,
                message_id TEXT UNIQUE, mentions_agent INTEGER
            )"""
        )
        await mod.db.commit()
        mod.effective_specs = lambda: [SimpleNamespace(id="hearth", agent="hearth", role="primary")]
        mod.get_agent_token = lambda shard: "example-token"

        first = await mod.maybe_send_first_greeting()
        second = await mod.maybe_send_first_greeting()
        async with mod.db.execute("SELECT COUNT(*) FROM message_queue") as cur:
            count = (await cur.fetchone())[0]
        await mod.db.close()
        return first, second, count

    first, second, count = asyncio.run(_run())
    assert first is True
    assert second is False
    assert count == 1


def test_greeting_none_on_existing_install(tmp_path, monkeypatch):
    _init_ws(tmp_path, with_persona=True, with_marker=False)
    monkeypatch.setenv("DISCORD_BOT_TOKEN_PRIMARY", "example-token")
    mod = _load_agent_server(tmp_path)
    mod.effective_specs = lambda: [SimpleNamespace(id="hearth", agent="hearth", role="primary")]
    mod.get_agent_token = lambda shard: "example-token"
    assert asyncio.run(mod.maybe_send_first_greeting()) is False


# ---------------------------------------------------------- extra agents ----

def test_extra_agents_validation(tmp_path):
    assert sa.slugify_agent_name("Ledger") == "ledger"
    assert sa.slugify_agent_name("!!!") == ""
    assert sa.slugify_agent_name("123") == ""

    def check(extra):
        p = tmp_path / "a.json"
        p.write_text(json.dumps({**BASE_ANSWERS, "extra_agents": extra}))
        return sa.load(p, env={})[1]

    assert check([{"name": "Ledger", "job": "Keep the books.", "voice": "dry"}]) == []
    assert any("duplicate" in e for e in check([
        {"name": "Ledger", "job": "Books."},
        {"name": "ledger", "job": "Other books."},
    ]))
    assert any("needs a job" in e for e in check([{"name": "Ledger", "job": "  "}]))
    assert any("leaves nothing usable" in e for e in check([{"name": "!!!", "job": "Books."}]))


def test_create_custom_agent_script(tmp_path):
    _init_ws(tmp_path, with_persona=False, with_marker=False)
    (tmp_path / "config" / "channels.json").write_text(json.dumps({
        "channels": {"general": {"id": "1000000000000003"}, "ledger": {"id": "1000000000000099"}}
    }))
    (tmp_path / "agents" / "templates").mkdir(parents=True, exist_ok=True)
    for name in ("custom.md", "primary.md", "monitor.md"):
        (tmp_path / "agents" / "templates" / name).write_text((ROOT / "agents" / "templates" / name).read_text())

    env = dict(os.environ, WORKSPACE_ROOT=str(tmp_path))
    res = subprocess.run(
        ["bash", str(ROOT / "bin" / "create-agent.sh"),
         "--template", "custom",
         "--display-name", "Ledger",
         "--job", "Keep the books.",
         "--voice", "dry",
         "--channel", "ledger",
         "ledger"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    prompt = (tmp_path / "agents" / "ledger" / "SYSTEM_PROMPT.md").read_text()
    assert "Keep the books." in prompt
    assert "Voice: Dry: some wit, no fuss." in prompt
    agents_yaml = (tmp_path / "config" / "agents.yaml").read_text()
    assert "name: Ledger" in agents_yaml
    assert "role: custom" in agents_yaml
