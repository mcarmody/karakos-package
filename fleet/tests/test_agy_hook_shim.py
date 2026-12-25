"""Tests for lib/agy_hook_shim.py and bin/agy-hooks-install.py (PreToolUse guards under agy).

Offline: tmp home and workspace, tiny Python hook scripts, no agy.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(REPO / "lib"))

import agy_hook_shim as shim  # noqa: E402
import agy_transcript_export as ate  # noqa: E402

CONV = "11111111-2222-3333-4444-555555555555"


def _script(tmp_path: Path, name: str, body: str) -> str:
    p = tmp_path / "hooks" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text("#!/usr/bin/env python3\nimport sys, json\n" + body)
    p.chmod(0o755)
    return str(p)


def _settings(tmp_path: Path, hooks=(), deny=(), where="home") -> Path:
    """hooks: [(matcher, command, timeout|None)]"""
    groups = []
    for matcher, command, timeout in hooks:
        h = {"type": "command", "command": command}
        if timeout is not None:
            h["timeout"] = timeout
        groups.append({"matcher": matcher, "hooks": [h]})
    data = {"hooks": {"PreToolUse": groups}, "permissions": {"deny": list(deny)}}
    if where == "home":
        p = tmp_path / "home" / ".claude" / "settings.json"
    else:
        p = tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / "amos" / ".claude" / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))
    return p


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGY_HOOK_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("AGY_HOOK_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("AGY_HOOK_USER_SETTINGS", raising=False)
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / "amos").mkdir(parents=True, exist_ok=True)


def _payload(tmp_path, command="echo hi", name="run_command", args=None, cwd=None):
    return {
        "conversationId": CONV, "cwd": str(cwd or tmp_path / "work"), "hookEventName": "PreToolUse",
        "toolCall": {"id": "t1", "name": name, "args": args if args is not None else {"CommandLine": command}},
    }


def _run(tmp_path, payload=None, **kw):
    (tmp_path / "work").mkdir(exist_ok=True)
    return shim.pretool(payload or _payload(tmp_path), home=tmp_path / "home",
                        workspace_dir=tmp_path / "ws", **kw)


def _audit(tmp_path):
    return [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]


DENY2 = "sys.stderr.write('nope from hook'); sys.exit(2)\n"


def test_matcher_bash_matches_run_command(tmp_path):
    s = _script(tmp_path, "deny.py", DENY2)
    _settings(tmp_path, [("Bash", s, None)])
    out = _run(tmp_path)
    assert out["decision"] == "deny" and "nope from hook" in out["reason"]
    # a Read is not matched by the Bash matcher
    out = _run(tmp_path, _payload(tmp_path, name="read_file", args={"Path": "/x"}))
    assert out == {"decision": "ask"}


def test_matcher_alternation_matches_mcp_tool(tmp_path):
    s = _script(tmp_path, "deny.py", DENY2)
    _settings(tmp_path, [("Bash|mcp__github__merge_pull_request", s, None)])
    p = _payload(tmp_path, name="call_mcp_tool",
                 args={"ServerName": "github", "ToolName": "merge_pull_request", "Arguments": {}})
    assert _run(tmp_path, p)["decision"] == "deny"
    assert shim.matches("Bash|mcp__x__y", "Bash") and not shim.matches("Bash", "BashX")
    assert shim.matches("", "anything") and shim.matches("*", "anything")


def test_exit2_denies_with_stderr_reason(tmp_path):
    _settings(tmp_path, [("*", _script(tmp_path, "d.py", DENY2), None)])
    out = _run(tmp_path)
    assert out == {"decision": "deny", "reason": "nope from hook"}


def test_json_permission_decision_deny_and_ask_both_deny(tmp_path):
    for dec in ("deny", "ask"):
        body = ("print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
                f"'permissionDecision': '{dec}', 'permissionDecisionReason': 'why {dec}'}}}}))\n")
        _settings(tmp_path, [("*", _script(tmp_path, f"j_{dec}.py", body), None)])
        out = _run(tmp_path)
        assert out == {"decision": "deny", "reason": f"why {dec}"}


def test_decision_block_denies(tmp_path):
    _settings(tmp_path, [("*", _script(tmp_path, "b.py",
                                       "print(json.dumps({'decision': 'block', 'reason': 'blocked it'}))\n"), None)])
    assert _run(tmp_path) == {"decision": "deny", "reason": "blocked it"}


def test_clean_run_returns_ask_not_allow(tmp_path):
    _settings(tmp_path, [("*", _script(tmp_path, "ok.py", "sys.stdin.read()\n"), None)])
    out = _run(tmp_path)
    assert out == {"decision": "ask"}
    rows = _audit(tmp_path)
    assert rows[-1]["decision"] == "ask" and rows[-1]["hooks"][0]["script"] == "ok.py"
    assert rows[-1]["claude_tool"] == "Bash" and rows[-1]["event"] == "PreToolUse"


def test_pretool_never_prints_empty_object(tmp_path, monkeypatch, capsys):
    _settings(tmp_path, [("*", _script(tmp_path, "ok.py", "pass\n"), None),
                         ("*", _script(tmp_path, "raise_bash_timeout.py", DENY2), None)])
    assert "decision" in _run(tmp_path)  # clean + skip-list path
    # fail-open path through main()
    monkeypatch.setattr(shim, "pretool", lambda payload: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(_payload(tmp_path))))
    assert shim.main(["PreToolUse"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == {"decision": "ask"}


def test_updated_input_maps_back_to_commandline(tmp_path):
    body = ("print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
            "'updatedInput': {'command': 'echo rewritten'}}}))\n")
    _settings(tmp_path, [("Bash", _script(tmp_path, "rw.py", body), None)])
    out = _run(tmp_path)
    assert out == {"decision": "ask", "overwrite": {"CommandLine": "echo rewritten"}}


def test_hosted_gate_wrapper_stripped_and_env_kept(tmp_path):
    marker = tmp_path / "marker.txt"
    body = f"open({str(marker)!r}, 'w').write(__import__('os').environ.get('MY_FLAG', 'unset'))\n"
    real = _script(tmp_path, "real.py", body)
    gate = _script(tmp_path, "hosted_gate.py", "sys.stderr.write('gate ran'); sys.exit(2)\n")
    cmd = f"{gate} MY_FLAG=on {real}"
    assert shim.strip_gate(cmd) == ["env", "MY_FLAG=on", real]
    assert shim.strip_gate(f"{gate} {real}") == [real]
    _settings(tmp_path, [("*", cmd, None)])
    assert _run(tmp_path) == {"decision": "ask"}
    assert marker.read_text() == "on"


def test_home_expansion_uses_real_home(tmp_path):
    assert shim.strip_gate("$HOME/a/b.py x", home="/h") == ["/h/a/b.py", "x"]
    assert shim.strip_gate("${HOME}/a ~/c", home="/h") == ["/h/a", "/h/c"]


def test_skip_list_scripts_are_not_run(tmp_path):
    cmds = [_script(tmp_path, n, DENY2) for n in sorted(shim.SKIP_SCRIPTS)]
    _settings(tmp_path, [("*", c, None) for c in cmds]
              + [("*", "jq -c . ", None), ("*", "x/clear-browser-lock.sh --stale-only", None),
                 ("*", "x/ui-preview.sh", None)])
    out = _run(tmp_path)
    assert out == {"decision": "ask"}
    assert _audit(tmp_path)[-1]["hooks"] == []
    gated = f"{_script(tmp_path, 'hosted_gate.py', '')} {cmds[0]}"
    assert shim.is_skipped(gated)
    assert not shim.is_skipped(_script(tmp_path, "block_x.py", ""))


def test_permissions_deny_bash_prefix(tmp_path):
    _settings(tmp_path, deny=["Bash(gog gmail send:*)", "Bash(gog gmail drafts send:*)"])
    deny = lambda c: _run(tmp_path, _payload(tmp_path, c))  # noqa: E731
    out = deny("cd /x && gog gmail send --to a")
    assert out["decision"] == "deny" and "Blocked by permissions.deny rule Bash(gog gmail send:*)" in out["reason"]
    assert deny("gog gmail drafts create")["decision"] == "ask"
    assert deny("FOO=1 gog gmail drafts send")["decision"] == "deny"
    assert deny("echo x | gog gmail send")["decision"] == "deny"
    assert deny("echo gog gmail send")["decision"] == "ask"
    assert deny("gog gmail sendfoo")["decision"] == "ask"


def test_permissions_deny_mcp_name(tmp_path):
    _settings(tmp_path, deny=["mcp__claude_ai_Gmail__send_message"])
    p = _payload(tmp_path, name="call_mcp_tool",
                 args={"ServerName": "claude_ai_Gmail", "ToolName": "send_message", "Arguments": {"to": "a"}})
    assert _run(tmp_path, p)["decision"] == "deny"
    p["toolCall"]["args"]["ToolName"] = "search_threads"
    assert _run(tmp_path, p)["decision"] == "ask"
    assert shim.rule_denies("Weird(thing)", "Bash", {"command": "x"}) is False


def test_cwd_outside_agent_dirs_uses_user_settings_only(tmp_path):
    _settings(tmp_path, deny=["Bash(echo blocked-user:*)"])
    _settings(tmp_path, deny=["Bash(echo blocked-agent:*)"], where="agent")
    agent_cwd = tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / "amos"
    name, files = shim.settings_for(str(agent_cwd), home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    assert name == "amos" and len(files) == 2
    name, files = shim.settings_for(str(tmp_path / "work"), home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    assert name == "" and len(files) == 1
    assert _run(tmp_path, _payload(tmp_path, "echo blocked-agent x"))["decision"] == "ask"
    assert _run(tmp_path, _payload(tmp_path, "echo blocked-agent x", cwd=agent_cwd))["decision"] == "deny"
    assert _run(tmp_path, _payload(tmp_path, "echo blocked-user x"))["decision"] == "deny"


def test_transcript_hook_gets_exported_path(tmp_path, monkeypatch):
    brain = tmp_path / "brain"
    tpath = brain / CONV / ".system_generated" / "logs" / "transcript_full.jsonl"
    tpath.parent.mkdir(parents=True)
    tpath.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-11-29T10:00:00Z",
                                 "content": "<USER_REQUEST>\nhello\n</USER_REQUEST>"}) + "\n")
    monkeypatch.setattr(ate, "BRAIN_DIR", brain)
    monkeypatch.setattr(ate, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(ate, "STATE_DIR", tmp_path / "exstate")
    out_a, out_b = tmp_path / "a.txt", tmp_path / "b.txt"
    wr = "open({!r}, 'w').write(json.load(sys.stdin)['transcript_path'])\n"
    _settings(tmp_path, [
        ("*", _script(tmp_path, "block_build_on_lookinto.py", wr.format(str(out_a))), None),
        ("*", _script(tmp_path, "other.py", wr.format(str(out_b))), None)])
    agent_cwd = tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / "amos"
    assert _run(tmp_path, _payload(tmp_path, cwd=agent_cwd)) == {"decision": "ask"}
    got = out_a.read_text()
    assert got and Path(got).is_file() and "/agy-amos/" in got
    assert out_b.read_text() == ""


def test_timeout_is_non_blocking(tmp_path):
    slow = _script(tmp_path, "slow.py", "import time; time.sleep(30)\n")
    _settings(tmp_path, [("*", slow, 1)])
    out = _run(tmp_path)
    assert out == {"decision": "ask"}
    assert _audit(tmp_path)[-1]["hooks"][0]["rc"] == 124
    assert shim.run_hook(["/nonexistent/zzz"], {}, 1, None)[0] == 127


def test_exception_fails_open_and_audits(tmp_path, monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(shim, "settings_for", boom)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(_payload(tmp_path))))
    assert shim.main(["PreToolUse"]) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "ask"}
    row = _audit(tmp_path)[-1]
    assert row["decision"] == "ask" and "kaboom" in row["error"]


def test_other_events_answer_empty_object(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(_payload(tmp_path))))
    assert shim.main(["SessionStart"]) == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert _audit(tmp_path)[-1]["event"] == "SessionStart"


def test_install_merge_check_uninstall(tmp_path):
    spec = importlib.util.spec_from_file_location("agy_hooks_install", REPO / "bin" / "agy-hooks-install.py")
    inst = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inst)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "hooks.json").write_text(json.dumps({"other": {"Stop": []}}))
    args = ["--config-dir", str(cfg)]
    assert inst.main(args + ["--check"]) == 1
    assert inst.main(args + ["--dry-run"]) == 0
    assert "karakos-guards" not in json.loads((cfg / "hooks.json").read_text())
    assert inst.main(args) == 0
    data = json.loads((cfg / "hooks.json").read_text())
    assert data["other"] == {"Stop": []} and set(data["karakos-guards"]) == {
        "SessionStart", "PreToolUse", "PreInvocation", "Stop"}
    pre = data["karakos-guards"]["PreToolUse"][0]
    assert pre["matcher"] == "*" and pre["hooks"][0]["command"].endswith("bin/agy-hook-shim.py PreToolUse")
    assert inst.main(args + ["--check"]) == 0
    data["karakos-guards"]["Stop"][0]["timeout"] = 1
    (cfg / "hooks.json").write_text(json.dumps(data))
    assert inst.main(args + ["--check"]) == 1
    assert inst.main(args) == 0
    assert inst.main(args + ["--uninstall"]) == 0
    assert json.loads((cfg / "hooks.json").read_text()) == {"other": {"Stop": []}}
    assert not list(cfg.glob("*.tmp"))


# ---------------------------------------------------------------- SessionStart and PreInvocation

AGENT_DIR = "projects/pty-supervisor/agents/amos"


def _event_settings(tmp_path: Path, event: str, command: str, *, where: str = "agent") -> None:
    data = {"hooks": {event: [{"matcher": "", "hooks": [{"type": "command", "command": command}]}]}}
    p = (tmp_path / "ws" / AGENT_DIR / ".claude" / "settings.json") if where == "agent" \
        else (tmp_path / "home" / ".claude" / "settings.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


def _agent_cwd(tmp_path: Path) -> str:
    cwd = tmp_path / "ws" / AGENT_DIR
    cwd.mkdir(parents=True, exist_ok=True)
    return str(cwd)


def _start_payload(tmp_path: Path) -> dict:
    return {"conversationId": CONV, "cwd": _agent_cwd(tmp_path), "hookEventName": "SessionStart"}


def _prompt_payload(tmp_path: Path, last_user_input: str) -> dict:
    return {"conversationId": CONV, "cwd": _agent_cwd(tmp_path), "hookEventName": "PreInvocation",
            "lastUserInput": last_user_input}


def test_session_start_injects_additional_context(tmp_path):
    body = ("print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', "
            "'additionalContext': 'CTX-MARK'}}))\n")
    _event_settings(tmp_path, "SessionStart", _script(tmp_path, "ss.py", body))
    out = shim.session_start(_start_payload(tmp_path), home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    assert out == {"injectSteps": [{"systemMessage": {"systemMessage": "CTX-MARK"}}]}
    row = _audit(tmp_path)[-1]
    assert row["event"] == "SessionStart" and row["decision"] == "inject"
    assert row["hooks"][0]["script"] == "ss.py" and row["hooks"][0]["rc"] == 0


def test_session_start_plain_stdout_is_context(tmp_path):
    _event_settings(tmp_path, "SessionStart", _script(tmp_path, "plain.py", "print('PLAIN-CTX')\n"))
    out = shim.session_start(_start_payload(tmp_path), home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    assert out == {"injectSteps": [{"systemMessage": {"systemMessage": "PLAIN-CTX"}}]}


def test_session_start_outside_agent_dir_returns_empty(tmp_path):
    # A user-level SessionStart hook must not run for a cwd outside an agent directory.
    marker = tmp_path / "ran.txt"
    body = f"open({str(marker)!r}, 'w').write('ran')\nprint('SHOULD-NOT-APPEAR')\n"
    _event_settings(tmp_path, "SessionStart", _script(tmp_path, "user.py", body), where="home")
    payload = {"conversationId": CONV, "cwd": str(tmp_path / "work"), "hookEventName": "SessionStart"}
    (tmp_path / "work").mkdir(exist_ok=True)
    assert shim.session_start(payload, home=tmp_path / "home", workspace_dir=tmp_path / "ws") == {}
    assert not marker.exists()


def test_pre_invocation_runs_once_per_user_message(tmp_path):
    count = tmp_path / "count.txt"
    body = (f"import os\nopen({str(count)!r}, 'a').write('x')\n"
            "d = json.load(sys.stdin)\n"
            "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', "
            "'additionalContext': 'RECALL ' + d['prompt']}}))\n")
    _event_settings(tmp_path, "UserPromptSubmit", _script(tmp_path, "ups.py", body))
    kw = dict(home=tmp_path / "home", workspace_dir=tmp_path / "ws")

    first = shim.pre_invocation(_prompt_payload(tmp_path, "hello there"), **kw)
    assert first == {"injectSteps": [{"systemMessage": {"systemMessage": "RECALL hello there"}}]}
    assert shim.pre_invocation(_prompt_payload(tmp_path, "hello there"), **kw) == {}  # tool-loop call
    assert count.read_text() == "x"

    again = shim.pre_invocation(_prompt_payload(tmp_path, "a new question"), **kw)
    assert again["injectSteps"][0]["systemMessage"]["systemMessage"] == "RECALL a new question"
    assert count.read_text() == "xx"


def test_pre_invocation_cuts_system_prefix_at_message_marker(tmp_path):
    dump = tmp_path / "stdin.json"
    body = f"open({str(dump)!r}, 'w').write(json.dumps(json.load(sys.stdin)))\n"
    _event_settings(tmp_path, "UserPromptSubmit", _script(tmp_path, "dump.py", body))
    kw = dict(home=tmp_path / "home", workspace_dir=tmp_path / "ws")

    wrapped = "<USER_REQUEST>\nSYSTEM NOISE\n--- message ---\nhello there\n</USER_REQUEST>"
    shim.pre_invocation(_prompt_payload(tmp_path, wrapped), **kw)
    assert json.loads(dump.read_text())["prompt"] == "hello there"

    bare = "SYSTEM NOISE\n--- message ---\nsecond message"
    shim.pre_invocation(_prompt_payload(tmp_path, bare), **kw)
    assert json.loads(dump.read_text())["prompt"] == "second message"


def test_pre_invocation_hook_failure_does_not_repeat_on_next_call(tmp_path):
    count = tmp_path / "count.txt"
    body = f"open({str(count)!r}, 'a').write('x')\nraise SystemExit(1)\n"
    _event_settings(tmp_path, "UserPromptSubmit", _script(tmp_path, "boom.py", body))
    kw = dict(home=tmp_path / "home", workspace_dir=tmp_path / "ws")

    assert shim.pre_invocation(_prompt_payload(tmp_path, "same prompt"), **kw) == {}
    assert shim.pre_invocation(_prompt_payload(tmp_path, "same prompt"), **kw) == {}
    assert count.read_text() == "x"  # hash saved before the hook ran, so no second run


def test_pre_invocation_exit2_terminates_with_error_message(tmp_path):
    _event_settings(tmp_path, "UserPromptSubmit", _script(tmp_path, "block.py", DENY2))
    out = shim.pre_invocation(_prompt_payload(tmp_path, "blocked prompt"),
                              home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    assert out == {"injectSteps": [{"errorMessage": {"userMessage": "nope from hook"}}],
                   "terminationBehavior": "terminate"}
    assert _audit(tmp_path)[-1]["decision"] == "terminate"


def test_session_and_prompt_events_empty_object_when_no_context(tmp_path, monkeypatch, capsys):
    _event_settings(tmp_path, "SessionStart", _script(tmp_path, "quiet.py", "pass\n"))
    assert shim.session_start(_start_payload(tmp_path), home=tmp_path / "home",
                              workspace_dir=tmp_path / "ws") == {}
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(_start_payload(tmp_path))))
    assert shim.main(["SessionStart"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_skipped_session_and_prompt_calls_still_audit_one_row(tmp_path):
    kw = dict(home=tmp_path / "home", workspace_dir=tmp_path / "ws")
    (tmp_path / "work").mkdir(exist_ok=True)
    shim.session_start({"conversationId": CONV, "cwd": str(tmp_path / "work")}, **kw)
    _event_settings(tmp_path, "UserPromptSubmit", _script(tmp_path, "ups.py", "print('{}')\n"))
    shim.pre_invocation(_prompt_payload(tmp_path, "same"), **kw)
    shim.pre_invocation(_prompt_payload(tmp_path, "same"), **kw)  # repeat: skipped, still audited
    rows = _audit(tmp_path)
    assert [(r["event"], r["decision"]) for r in rows] == [
        ("SessionStart", "none"), ("PreInvocation", "none"), ("PreInvocation", "none")]
    assert rows[0]["reason"] == "outside agent dir"
    assert rows[2]["reason"] == "same prompt as the last model call"


# ---------------------------------------------------------------- Stop

def _stop_settings(tmp_path: Path, commands, agent="amos") -> None:
    groups = [{"matcher": "*", "hooks": [{"type": "command", "command": c}]} for c in commands]
    p = tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / agent / ".claude" / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"hooks": {"Stop": groups}}))


@pytest.fixture
def stop_env(tmp_path, monkeypatch):
    brain, projects, state = tmp_path / "brain", tmp_path / "projects", tmp_path / "state"
    brain.mkdir()
    monkeypatch.setattr(ate, "BRAIN_DIR", brain)
    monkeypatch.setattr(ate, "PROJECTS_DIR", projects)
    monkeypatch.setattr(ate, "STATE_DIR", state)
    monkeypatch.delenv("AGY_HOOKS_STOP", raising=False)
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-11-29T10:00:00Z",
         "content": "<USER_REQUEST>\nhi\n</USER_REQUEST>"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-11-29T10:00:01Z", "content": "first draft"},
        {"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": "2026-11-29T10:00:02Z", "content": "FINAL ANSWER"},
        {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-11-29T10:00:03Z", "content": ""},
    ]
    t = brain / CONV / ".system_generated" / "logs" / "transcript_full.jsonl"
    t.parent.mkdir(parents=True)
    t.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return {"transcript": t, "projects": projects}


def _stop_payload(tmp_path, n=0, cwd=None, transcript=None):
    agent_dir = tmp_path / "ws" / "projects" / "pty-supervisor" / "agents" / "amos"
    return {"conversationId": CONV, "cwd": str(cwd or agent_dir), "executionNum": n,
            "terminationReason": "model_stop", "continuationActive": False,
            "transcriptPath": str(transcript or ""), "lastUserInput": "hi"}


def _stop(tmp_path, payload):
    return shim.stop(payload, home=tmp_path / "home", workspace_dir=tmp_path / "ws")


def test_stop_blocks_with_feedback_prefix(tmp_path, stop_env):
    s = _script(tmp_path, "guard.py", "sys.stderr.write('fix X'); sys.exit(2)\n")
    _stop_settings(tmp_path, [s])
    out = _stop(tmp_path, _stop_payload(tmp_path, transcript=stop_env["transcript"]))
    assert out == {"decision": "continue", "reason": "Stop hook feedback:\n[guard.py] fix X"}
    row = [r for r in _audit(tmp_path) if r["event"] == "Stop"][-1]
    assert row["decision"] == "continue" and row["tool"] == "" and row["hooks"][0]["script"] == "guard.py"


def test_stop_json_block_and_two_blockers_in_order(tmp_path, stop_env):
    a = _script(tmp_path, "a.py", "print(json.dumps({'decision': 'block', 'reason': 'one'}))\n")
    b = _script(tmp_path, "b.py", "sys.stderr.write('two'); sys.exit(2)\n")
    _stop_settings(tmp_path, [a, b])
    out = _stop(tmp_path, _stop_payload(tmp_path, transcript=stop_env["transcript"]))
    assert out["reason"] == "Stop hook feedback:\n[a.py] one\n[b.py] two"


def test_stop_allows_returns_empty_object(tmp_path, stop_env):
    s = _script(tmp_path, "ok.py", "sys.exit(0)\n")
    _stop_settings(tmp_path, [s])
    assert _stop(tmp_path, _stop_payload(tmp_path, transcript=stop_env["transcript"])) == {}
    assert [r for r in _audit(tmp_path) if r["event"] == "Stop"][-1]["decision"] == "allow"


def test_stop_passes_exported_transcript_and_last_message(tmp_path, stop_env):
    dump = tmp_path / "dump.jsonl"
    s = _script(tmp_path, "dump.py", f"open({str(dump)!r}, 'a').write(sys.stdin.read() + '\\n')\n")
    _stop_settings(tmp_path, [s])
    for n in (0, 1):
        assert _stop(tmp_path, _stop_payload(tmp_path, n=n, transcript=stop_env["transcript"])) == {}
    first, second = [json.loads(l) for l in dump.read_text().splitlines()]
    assert first["transcript_path"].endswith(".jsonl") and "agy-amos" in first["transcript_path"]
    assert Path(first["transcript_path"]).is_file()
    assert first["last_assistant_message"] == "FINAL ANSWER"
    assert first["session_id"] == CONV and first["hook_event_name"] == "Stop"
    assert first["stop_hook_active"] is False and second["stop_hook_active"] is True


def test_stop_cap_at_execution_num_3(tmp_path, stop_env):
    s = _script(tmp_path, "guard.py", "sys.stderr.write('again'); sys.exit(2)\n")
    _stop_settings(tmp_path, [s])
    assert _stop(tmp_path, _stop_payload(tmp_path, n=2, transcript=stop_env["transcript"]))["decision"] == "continue"
    assert _stop(tmp_path, _stop_payload(tmp_path, n=3, transcript=stop_env["transcript"])) == {}
    assert [r for r in _audit(tmp_path) if r["event"] == "Stop"][-1]["decision"] == "cap"


def test_stop_off_env_returns_empty(tmp_path, stop_env, monkeypatch):
    s = _script(tmp_path, "guard.py", "sys.stderr.write('x'); sys.exit(2)\n")
    _stop_settings(tmp_path, [s])
    monkeypatch.setenv("AGY_HOOKS_STOP", "off")
    assert _stop(tmp_path, _stop_payload(tmp_path, transcript=stop_env["transcript"])) == {}


def test_stop_outside_agent_dir_returns_empty(tmp_path, stop_env):
    s = _script(tmp_path, "guard.py", "sys.stderr.write('x'); sys.exit(2)\n")
    _stop_settings(tmp_path, [s])
    (tmp_path / "work").mkdir()
    assert _stop(tmp_path, _stop_payload(tmp_path, cwd=tmp_path / "work", transcript=stop_env["transcript"])) == {}


def test_stop_skips_drift_hook(tmp_path, stop_env):
    drift = _script(tmp_path, "amos-drift-hook.py", "sys.stderr.write('drift'); sys.exit(2)\n")
    _stop_settings(tmp_path, [drift])
    assert _stop(tmp_path, _stop_payload(tmp_path, transcript=stop_env["transcript"])) == {}
