"""Subprocess env allowlist (2.0 step 1.6)."""
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import redact  # noqa: E402
import spawn_env  # noqa: E402
from harness import Harness  # noqa: E402
from test_permissions_policy import _spawn_and_capture, _write_agent  # noqa: E402

BASE = {
    "PATH": "/bin", "HOME": "/h", "LANG": "C", "LC_ALL": "C", "XDG_DATA_HOME": "/x",
    "https_proxy": "p", "ANTHROPIC_API_KEY": "ak", "CLAUDE_CODE_OAUTH_TOKEN": "ot",
    "DISCORD_BOT_TOKEN": "d1", "DISCORD_TOKEN_AMOS": "d2", "AGENT_SERVER_TOKEN": "st",
    "GITHUB_TOKEN": "gh", "RANDOM_THING": "r",
}


def test_tokens_absent_allowlisted_present():
    env = spawn_env.build_subprocess_env(BASE, {}, {})
    for k in ("DISCORD_BOT_TOKEN", "DISCORD_TOKEN_AMOS", "AGENT_SERVER_TOKEN",
              "GITHUB_TOKEN", "RANDOM_THING"):
        assert k not in env
    for k in ("PATH", "HOME", "LANG", "LC_ALL", "XDG_DATA_HOME", "https_proxy",
              "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        assert env[k] == BASE[k]


def test_layering_order():
    env = spawn_env.build_subprocess_env(
        {"HOME": "base", "PATH": "base"}, {"HOME": "agent", "PATH": "agent"},
        {"PATH": "extra"})
    assert env == {"HOME": "agent", "PATH": "extra"}


def test_ref_resolution_and_unresolved(caplog):
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        env = spawn_env.build_subprocess_env(
            BASE, {"GITHUB_TOKEN": "${GITHUB_TOKEN}", "GONE": "${NOPE}", "PLAIN": "v"}, {})
    assert env["GITHUB_TOKEN"] == "gh" and env["PLAIN"] == "v"
    assert "GONE" not in env
    assert "NOPE" in caplog.text


def test_agent_env_may_name_a_denied_token():
    env = spawn_env.build_subprocess_env(BASE, {"DISCORD_BOT_TOKEN": "${DISCORD_BOT_TOKEN}"}, {})
    assert env["DISCORD_BOT_TOKEN"] == "d1"


def test_passthrough_flag_and_production_refusal(caplog):
    assert spawn_env.passthrough_requested({}) is False
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        assert spawn_env.passthrough_requested({"KARAKOS_ENV_PASSTHROUGH": "1"}) is True
    assert "Debugging only" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        assert spawn_env.passthrough_requested(
            {"KARAKOS_ENV_PASSTHROUGH": "1", "KARAKOS_ENV": "production"}) is False
    assert "refused" in caplog.text


# -- ${secret:<name>} ---------------------------------------------------------

MARKER = "MARKER-VALUE-must-never-appear-12345"


def _secrets(tmp_path, **files):
    folder = tmp_path / "config" / "secrets"
    folder.mkdir(parents=True)
    for name, data in files.items():
        (folder / name).write_bytes(data if isinstance(data, bytes) else data.encode())
    return folder


def _resolve(tmp_path, ref, **base):
    return spawn_env.build_subprocess_env(
        {"WORKSPACE_ROOT": str(tmp_path), **base}, {"GOT": ref}, {})


@pytest.mark.parametrize("stored, expected", [
    (MARKER, MARKER),
    (MARKER + "\n", MARKER),
    (MARKER + "\r\n", MARKER),
    (MARKER + "\n\n", MARKER + "\n"),     # one newline only
    ("  " + MARKER + " ", "  " + MARKER + " "),
])
def test_secret_ref_reads_the_file(tmp_path, stored, expected, caplog):
    _secrets(tmp_path, **{"gog-keyring-password": stored})
    with caplog.at_level(logging.DEBUG):
        env = _resolve(tmp_path, "${secret:gog-keyring-password}")
    assert env["GOT"] == expected
    assert MARKER not in caplog.text


def test_secret_ref_honours_secrets_dir_and_karakos_home(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "abc").write_text("from-override")
    assert _resolve(tmp_path, "${secret:abc}", SECRETS_DIR=str(other))["GOT"] == "from-override"
    home = tmp_path / "home"
    _secrets(home, abc="from-home")
    assert _resolve(tmp_path, "${secret:abc}", KARAKOS_HOME=str(home))["GOT"] == "from-home"


def test_secret_ref_missing_warns_by_name_and_omits(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        env = _resolve(tmp_path, "${secret:not-there}")
    assert "GOT" not in env
    assert "not-there" in caplog.text


@pytest.mark.parametrize("ref", [
    "${secret:../.env}", "${secret:Abc}", "${secret:a}", "${secret:}", "${secret:a/b}",
    "${secret:abc\n}", "${secret:%s}" % MARKER,
])
def test_secret_ref_bad_name_is_omitted_and_not_echoed(tmp_path, ref, caplog):
    _secrets(tmp_path, abc=MARKER)
    (tmp_path / "config" / ".env").write_text(MARKER)
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        env = _resolve(tmp_path, ref)
    assert "GOT" not in env
    assert "valid secret name" in caplog.text
    assert MARKER not in caplog.text


def test_secret_ref_refuses_a_link_that_leaves_the_folder(tmp_path, caplog):
    folder = _secrets(tmp_path, inside="ok-inside")
    outside = tmp_path / "outside"
    outside.write_text(MARKER)
    (folder / "escape").symlink_to(outside)
    (folder / "alias").symlink_to(folder / "inside")
    (folder / "sub").mkdir()
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        assert "GOT" not in _resolve(tmp_path, "${secret:escape}")
        assert "GOT" not in _resolve(tmp_path, "${secret:sub}")
    assert "leaves the secrets folder" in caplog.text
    assert MARKER not in caplog.text
    assert _resolve(tmp_path, "${secret:alias}")["GOT"] == "ok-inside"


@pytest.mark.parametrize("data", [b"a\x00b", b"\xff\xfe", b"x" * (64 * 1024 + 1)])
def test_secret_ref_unusable_contents_are_omitted(tmp_path, data):
    _secrets(tmp_path, abc=data)
    assert "GOT" not in _resolve(tmp_path, "${secret:abc}")


def test_secret_ref_fifo_does_not_hang(tmp_path):
    os.mkfifo(_secrets(tmp_path) / "pipe")
    assert "GOT" not in _resolve(tmp_path, "${secret:pipe}")


def test_secret_ref_is_masked_in_turn_logs_under_any_variable_name(tmp_path):
    redact.clear_literals()
    _secrets(tmp_path, abc=MARKER)
    try:
        assert _resolve(tmp_path, "${secret:abc}")["GOT"] == MARKER
        assert MARKER not in redact.redact_text(f"the agent printed {MARKER}")
    finally:
        redact.clear_literals()


def test_spawn_env_secret_reaches_the_env_and_no_argv_or_log(
        monkeypatch, tmp_workspace, caplog):
    """Through the real agent server, with only the process launch faked."""
    folder = tmp_workspace / "config" / "secrets"
    folder.mkdir(parents=True)
    (folder / "gog-keyring-password").write_text(MARKER + "\n")
    _write_agent(tmp_workspace, "env-agent",
                 {"env": {"GOG_KEYRING_PASSWORD": "${secret:gog-keyring-password}"}})
    monkeypatch.delenv("SECRETS_DIR", raising=False)
    monkeypatch.delenv("KARAKOS_HOME", raising=False)
    with caplog.at_level(logging.DEBUG):
        captured = _spawn_and_capture(monkeypatch, tmp_workspace, "env-agent")
    assert captured["kwargs"]["env"]["GOG_KEYRING_PASSWORD"] == MARKER
    assert MARKER not in json.dumps([str(a) for a in captured["cmd"]])
    assert MARKER not in caplog.text


# -- harness: the fake claude records its real environment -------------------

def test_secret_absent_from_subprocess_unless_named(harness, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN_X", "secret")
    monkeypatch.setenv("NAMED_SECRET", "granted")
    h = harness(agents={"a": {"env": {"NAMED_SECRET": "${NAMED_SECRET}"}}, "b": {}})

    async def scenario():
        async with h:
            h.script(default={"text": "env:{{env:DISCORD_BOT_TOKEN_X}}|{{env:NAMED_SECRET}}|{{env:KARAKOS_AGENT}}"})
            await h.send("a", "hi")
            await h.wait_idle("a")
            await h.send("b", "hi")
            await h.wait_idle("b")

    asyncio.run(scenario())
    assert h.queue_rows("a")[0]["response"] == "env:|granted|a"
    assert h.queue_rows("b")[0]["response"] == "env:||b"
