#!/usr/bin/env python3
"""
Tests for the PreToolUse login-read guard (system/hooks/block-logins-read.py).

HOME and the workspace are moved into tmp_path, so no real file is read, created or required to
exist: the protected files do not exist here, and the hook still has to deny them (realpath, not
strict).
"""

import importlib.util
import io
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import PACKAGE_ROOT

HOOK_PATH = PACKAGE_ROOT / "system" / "hooks" / "block-logins-read.py"


@pytest.fixture(scope="module")
def hook_mod():
    spec = importlib.util.spec_from_file_location("block_logins_read", HOOK_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def env(hook_mod, tmp_path, monkeypatch):
    home = tmp_path / "home"
    ws = home / "kp"
    (ws / "data").mkdir(parents=True)
    (ws / "config" / "secrets").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WORKSPACE_ROOT", str(ws))
    for name in ("KARAKOS_HOME", "SECRETS_DIR", "LOGINS_DB_PATH", "LOGINS_KEY_PATH",
                 "LOGINS_RELEASE_TOKEN_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(hook_mod, "LOG", tmp_path / "logs" / "blocked-logins-read.jsonl")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    return {"hook": hook_mod, "home": home, "ws": ws, "tmp": tmp_path, "fixtures": fixtures}


def run(env, tool_input=None, tool_name="Bash", cwd=None, raw=None, extra=None):
    hook = env["hook"]
    if raw is None:
        payload = {"tool_name": tool_name, "tool_input": tool_input or {}, "cwd": str(cwd or env["tmp"])}
        payload.update(extra or {})
        raw = json.dumps(payload)
    stdin = io.StringIO(raw)
    stdin.isatty = lambda: False
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = stdin, io.StringIO()
    try:
        rc = hook.main()
        out = sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    assert rc == 0
    return json.loads(out) if out.strip() else None


def bash(env, command, **kw):
    return run(env, {"command": command}, **kw)


def denied(result):
    return bool(result) and result["hookSpecificOutput"]["permissionDecision"] == "deny"


class TestDenied:
    @pytest.mark.parametrize("template", [
        "cat ~/kp/config/secrets/logins-key",
        "cat $HOME/kp/config/secrets/logins-release-token",
        'cat "${{HOME}}/kp/config/secrets/logins-key"',
        "sqlite3 ~/kp/data/logins.db .dump",
        "sqlite3 ~/kp/data/logins.db-wal .dump",
        "cp ~/kp/config/secrets/logins-release-token {fix}/t",
        "base64 ~/kp/config/secrets/logins-key",
        "cat {home}/kp/config/secrets/logins-key",
        "head -c 10 --file=~/kp/config/secrets/logins-key",
        "FOO=~/kp/config/secrets/logins-key env | head",
        "cat < ~/kp/config/secrets/logins-key",
        "cat <~/kp/config/secrets/logins-key",
        "ls > ~/kp/config/secrets/logins-key",
        "echo $(cat ~/kp/config/secrets/logins-key)",
        "echo `cat ~/kp/config/secrets/logins-key`",
        "xargs cat <<< ~/kp/config/secrets/logins-key",
        "ls ~/kp/config/secrets/logins-key | xargs cat",
        "stat -c %n ~/kp/config/secrets/logins-key | xargs cat",
        "test -f ~/kp/config/secrets/logins-key && cat ~/kp/config/secrets/logins-key",
        "cat ~/kp/config/secrets/logins-*",
        "cat ~/kp/config/secrets/*",
        "cat ~/kp/data/logins.d?",
        "cat ~/kp/config/secrets/login[s]-key",
        "cat ~/kp/config/*/logins-key",
        "cd ~/kp/config/secrets && cat logins-key",
        "cd ~/kp/data; sqlite3 logins.db .tables",
        "bash -c 'cat ~/kp/config/secrets/logins-key'",
        "sh -c \"cat $HOME/kp/config/secrets/logins-release-token\"",
        "bash -c \"bash -c 'cat ~/kp/config/secrets/logins-key'\"",
        "rg x ~/kp/data",
        "tar czf {fix}/x.tgz ~/kp/config/secrets",
        "rsync -a ~/kp/config/secrets/ {fix}/",
        "cat {home}/kp/config/secrets/../secrets/logins-key",
        "sudo -u someone cat ~/kp/config/secrets/logins-key",
        "rg x ~/kp/config",
        "grep -r x $HOME/kp/config",
        "python3 -c \"open('{home}/kp/config/secrets/logins-key')\"",
        "python3 -c \"import os; open(os.path.expanduser('~/kp/config/secrets/logins-key'))\"",
        "node -e \"require('fs').readFileSync(process.env.HOME + '/kp/data/logins.db')\"",
        "python3 - <<'EOF'\nprint(open('{home}/kp/config/secrets/logins-key').read())\nEOF",
        "bash <<'EOF'\ncat ~/kp/config/secrets/logins-key\nEOF",
    ])
    def test_bash_denied(self, env, template):
        cmd = template.format(home=env["home"], fix=env["fixtures"])
        assert denied(bash(env, cmd)), cmd

    def test_python_open_by_relative_path_is_caught_by_r2(self, env):
        # No absolute path and no ~ in the text: only the "protected directory + protected name" rule sees it.
        cmd = "python3 -c \"print(open('config/secrets/logins-key').read())\""
        assert denied(bash(env, cmd, cwd=env["ws"]))
        assert denied(bash(env, "python3 -c \"import sqlite3; sqlite3.connect('data/logins.db')\"", cwd=env["ws"]))

    def test_symlink_to_the_key(self, env):
        link = env["fixtures"] / "innocent.txt"
        os.symlink(env["ws"] / "config" / "secrets" / "logins-key", link)  # dangling: the key does not exist
        assert denied(bash(env, f"cat {link}"))
        assert denied(bash(env, "cat innocent.txt", cwd=env["fixtures"]))
        assert denied(run(env, {"file_path": str(link)}, tool_name="Read"))

    def test_symlink_to_the_data_dir(self, env):
        link = env["fixtures"] / "d"
        os.symlink(env["ws"] / "data", link)
        assert denied(bash(env, f"cat {link}/logins.db"))
        assert denied(bash(env, f"rg x {link}"))
        secrets_link = env["fixtures"] / "s"
        os.symlink(env["ws"] / "config" / "secrets", secrets_link)
        assert denied(bash(env, f"cp -r {secrets_link} /dev/null"))

    def test_relative_to_cwd(self, env):
        secrets = env["ws"] / "config" / "secrets"
        assert denied(bash(env, "cat logins-key", cwd=secrets))
        assert denied(bash(env, "cat ./logins-release-token", cwd=secrets))
        assert denied(bash(env, "cat ../config/secrets/logins-key", cwd=env["ws"] / "data"))

    @pytest.mark.parametrize("tool,field,rel", [
        ("Read", "file_path", "kp/data/logins.db"),
        ("Read", "file_path", "kp/data/logins.db-wal"),
        ("Read", "file_path", "kp/data/logins.db-shm"),
        ("Read", "file_path", "kp/data/logins.db-journal"),
        ("Read", "file_path", "kp/config/secrets/logins-key"),
        ("Read", "file_path", "kp/config/secrets/logins-key.bak"),
        ("Edit", "file_path", "kp/config/secrets/logins-release-token"),
        ("Write", "file_path", "kp/config/secrets/logins-key"),
        ("MultiEdit", "file_path", "kp/data/logins.db"),
        ("NotebookEdit", "notebook_path", "kp/data/logins.db"),
        ("Grep", "path", "kp/config/secrets/logins-key"),
        ("Grep", "path", "kp/config/secrets"),
        ("Grep", "path", "kp/data"),
        ("Grep", "path", "kp/config"),
        ("Glob", "path", "kp/config/secrets"),
    ])
    def test_path_tools_denied(self, env, tool, field, rel):
        assert denied(run(env, {field: str(env["home"] / rel)}, tool_name=tool)), (tool, rel)

    def test_path_tool_tilde_and_home_forms(self, env):
        assert denied(run(env, {"file_path": "~/kp/config/secrets/logins-key"}, tool_name="Read"))
        assert denied(run(env, {"file_path": "$HOME/kp/data/logins.db"}, tool_name="Read"))
        relative = os.path.relpath(env["ws"] / "config" / "secrets" / "logins-key", env["fixtures"])
        assert relative.startswith("..")
        assert denied(run(env, {"file_path": relative}, tool_name="Read", cwd=env["fixtures"]))

    def test_deny_shape_and_reason(self, env):
        out = bash(env, "cat ~/kp/config/secrets/logins-key")
        h = out["hookSpecificOutput"]
        assert h["hookEventName"] == "PreToolUse"
        assert h["permissionDecision"] == "deny"
        assert h["permissionDecisionReason"].startswith("Reading the website login store, its key or its release token is refused")
        assert "Use the Logins screen in the dashboard" in h["permissionDecisionReason"]

    def test_log_has_no_command_and_no_path(self, env):
        bash(env, "cat ~/kp/config/secrets/logins-key", extra={"agent_id": "a1", "agent_type": "general"})
        run(env, {"file_path": str(env["ws"] / "data/logins.db")}, tool_name="Read")
        lines = (env["tmp"] / "logs" / "blocked-logins-read.jsonl").read_text().strip().splitlines()
        assert len(lines) == 2
        for line in lines:
            entry = json.loads(line)
            assert set(entry) == {"ts", "rule", "tool", "agent_id", "agent_type"}
            assert "logins" not in line and "/kp/" not in line
        assert json.loads(lines[0])["agent_id"] == "a1"


class TestAllowed:
    @pytest.mark.parametrize("template", [
        "rg logins.db lib/",
        'rg -n "logins-key" docs/',
        "ls -la ~/kp/config/secrets",
        "ls ~/kp/data",
        "stat ~/kp/data/logins.db",
        "stat -c %a $HOME/kp/config/secrets/logins-key",
        "test -f ~/kp/config/secrets/logins-key",
        "[ -r ~/kp/config/secrets/logins-release-token ]",
        "[[ -f ~/kp/data/logins.db ]]",
        "getfacl ~/kp/config/secrets/logins-key",
        "namei -l ~/kp/config/secrets/logins-key",
        "ls ~/kp/config/secrets/logins-*",
        "cd ~/kp/config/secrets",
        "cd ~/kp/config/secrets && ls -la",
        "echo ~/kp/data",
        "cat {fix}/x/logins.db",
        "LOGINS_DB_PATH={fix}/xyz/logins.db npx vitest run lib/logins",
        "git log -- lib/logins/",
        "git status",
        "curl -s http://127.0.0.1:3000/api/logins/release",
        "cat ~/kp/config/secrets-notes.md",
        "cat ~/kp/data/other.db",
        "ls ~/kp",
        "cat ~/kp/data/asks/ask-0123abcd.json",
        "cp -r ~/kp/agents {fix}",
        "rg x ~/kp/agents",
        "sqlite3 {fix}/logins.db .tables",
    ])
    def test_bash_allowed(self, env, template):
        cmd = template.format(home=env["home"], fix=env["fixtures"])
        assert not denied(bash(env, cmd)), cmd

    @pytest.mark.parametrize("tool,field,rel", [
        ("Read", "file_path", "kp/config/agents.yaml"),
        ("Read", "file_path", "kp/data/other.db"),
        ("Read", "file_path", "kp/README.md"),
        ("Grep", "path", "kp/agents"),
        ("Glob", "path", "kp/agents"),
        ("Read", "file_path", "kp/config/secrets"),
        ("Edit", "file_path", "kp/data"),
        ("Glob", "path", "kp/data"),
    ])
    def test_path_tools_allowed(self, env, tool, field, rel):
        assert not denied(run(env, {field: str(env["home"] / rel)}, tool_name=tool)), (tool, rel)

    def test_temp_fixture_named_logins_db(self, env):
        fixture = env["fixtures"] / "logins.db"
        assert not denied(bash(env, f"cat {fixture}"))
        assert not denied(run(env, {"file_path": str(fixture)}, tool_name="Read"))

    def test_nothing_logged_when_allowed(self, env):
        bash(env, "git status")
        assert not (env["tmp"] / "logs").exists()


class TestInputHandling:
    def test_malformed_json_fails_open(self, env):
        assert run(env, raw="{not json") is None
        assert run(env, raw="[]") is None
        assert run(env, raw="") is None

    def test_other_tools_and_empty_input_ignored(self, env):
        assert run(env, {"file_path": str(env["ws"] / "config/secrets/logins-key")}, tool_name="WebFetch") is None
        assert run(env, {"command": ""}) is None
        assert run(env, {}) is None
        assert run(env, {"file_path": None}, tool_name="Read") is None
        assert run(env, {"file_path": ""}, tool_name="Read") is None


class TestWorkspace:
    @pytest.mark.parametrize("command", [
        "cat $WORKSPACE_ROOT/config/secrets/logins-key",
        'cat "${WORKSPACE_ROOT}/config/secrets/logins-release-token"',
        "sqlite3 $WORKSPACE_ROOT/data/logins.db .dump",
    ])
    def test_workspace_variables(self, env, command):
        assert denied(bash(env, command))

    def test_karakos_home_comes_first(self, env, monkeypatch):
        other = env["tmp"] / "other"
        monkeypatch.setenv("KARAKOS_HOME", str(other))
        assert denied(run(env, {"file_path": str(other / "data" / "logins.db")}, tool_name="Read"))

    def test_checkout_when_no_variable(self, env, monkeypatch):
        monkeypatch.delenv("WORKSPACE_ROOT")
        key = PACKAGE_ROOT / "config" / "secrets" / "logins-key"
        assert denied(run(env, {"file_path": str(key)}, tool_name="Read"))

    def test_overridden_locations(self, env, monkeypatch):
        moved = env["tmp"] / "moved"
        monkeypatch.setenv("SECRETS_DIR", str(moved / "drop"))
        monkeypatch.setenv("LOGINS_DB_PATH", str(moved / "store.db"))
        assert denied(run(env, {"file_path": str(moved / "drop" / "logins-key")}, tool_name="Read"))
        assert denied(run(env, {"file_path": str(moved / "store.db")}, tool_name="Read"))

    def test_log_goes_to_the_workspace(self, env, monkeypatch):
        monkeypatch.setattr(env["hook"], "LOG", None)
        bash(env, "cat ~/kp/config/secrets/logins-key")
        assert (env["ws"] / "logs" / "blocked-logins-read.jsonl").is_file()

    def test_wired_in_the_shipped_settings(self):
        settings = json.loads((PACKAGE_ROOT / "config" / "claude-settings.json").read_text())
        groups = [g for g in settings["hooks"]["PreToolUse"]
                  if any(h["command"].endswith("block-logins-read.py") for h in g["hooks"])]
        assert len(groups) == 1
        assert set(groups[0]["matcher"].split("|")) == {
            "Bash", "Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob"}


class TestRefusalNamesWhatMatched:
    @pytest.mark.parametrize("command,part", [
        ("rg x ~/kp/data", "the argument `~/kp/data` is a folder that holds these files; search a folder"),
        ("cat notes.txt ~/kp/config/secrets/logins-*", "the argument `~/kp/config/secrets/logins-*` is one of"),
        ("tar czf x.tgz ~/kp/config/secrets", "the argument `~/kp/config/secrets` is the folder"),
        ("bash -c 'rg x ~/kp/data'", "the argument `~/kp/data` is a folder"),
        ("python3 -c \"open('config/secrets/logins-key')\"", "holds both `config/secrets` and `logins-key`"),
    ])
    def test_bash(self, env, command, part):
        reason = bash(env, command)["hookSpecificOutput"]["permissionDecisionReason"]
        assert reason.startswith(env["hook"].REASON) and part in reason

    def test_path_tool(self, env):
        out = run(env, {"path": "~/kp/data"}, tool_name="Grep")
        assert "`path` is `~/kp/data`" in out["hookSpecificOutput"]["permissionDecisionReason"]

    def test_a_long_argument_is_cut_and_never_logged(self, env):
        out = bash(env, "cat ~/kp/config/secrets/" + "../secrets/" * 60 + "logins-key")
        assert len(out["hookSpecificOutput"]["permissionDecisionReason"]) < len(env["hook"].REASON) + 350
        assert "secrets" not in env["hook"].LOG.read_text()
