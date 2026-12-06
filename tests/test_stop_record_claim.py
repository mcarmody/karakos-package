"""Tests for system/hooks/stop-record-claim.py.

Ported from the household suite. The detection tests call the hook's
functions; the hook tests run the real script with the JSON Claude Code sends
a Stop hook, against a temp transcript.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-record-claim.py"

_spec = importlib.util.spec_from_file_location("stop_record_claim", HOOK)
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)
find_claim = rc.find_claim

FAIL_REPLY = "It has been noted in both personnel files."


def user(text, uuid=None):
    ev = {"uuid": uuid} if uuid else {}
    return {**ev, "type": "user", "message": {"role": "user", "content": text}}


def tool(name, **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": name, "input": inp}]}}


def result():
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}}


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def write(tmp_path, events):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return p


def run(tmp_path, tp, sid="s1", **extra):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    env.pop("RECORD_CLAIM_OFF", None)
    payload = {"session_id": sid, "transcript_path": str(tp), **extra}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return r.stdout.strip()


def test_blocks_lounge_failure(tmp_path):
    tp = write(tmp_path, [user("the personnel files?"), say(FAIL_REPLY)])
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert out["reason"].startswith('record claim: the reply says "')
    assert "been noted in both personnel" in out["reason"]
    assert "Either make the write now, or retract the claim" in out["reason"]


def test_blocks_ive_logged_in_journal(tmp_path):
    tp = write(tmp_path, [user("log it"), say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_same_reply_with_write_passes(tmp_path):
    tp = write(tmp_path, [user("note it"),
                          tool("Write", file_path="/tmp/x.md", content="x"), result(),
                          say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""


def test_future_phrasing_passes(tmp_path):
    tp = write(tmp_path, [user("note it"), say("I'll note it in the file.")])
    assert run(tmp_path, tp) == ""


def test_negated_phrasing_passes(tmp_path):
    tp = write(tmp_path, [user("was it noted?"), say("It has not been noted.")])
    assert run(tmp_path, tp) == ""


def test_no_claim_passes(tmp_path):
    tp = write(tmp_path, [user("hi"), say("Morning. The garden looks fine today.")])
    assert run(tmp_path, tp) == ""


def test_blocks_once_per_turn(tmp_path):
    tp = write(tmp_path, [user("go"), say(FAIL_REPLY)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert run(tmp_path, tp, stop_hook_active=True) == ""


def test_write_in_previous_turn_does_not_count(tmp_path):
    tp = write(tmp_path, [user("first"), tool("Write", file_path="a", content="b"), result(),
                          say("Done."), user("second"), say(FAIL_REPLY)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_stop_hook_feedback_does_not_split_turn(tmp_path):
    tp = write(tmp_path, [user("go"), tool("Edit", file_path="a", old_string="x", new_string="y"),
                          result(), user("Stop hook feedback: something"), say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""


def test_memory_mcp_tool_exempts(tmp_path):
    tp = write(tmp_path, [user("go"), tool("mcp__amos-tools__memory_store", text="x"), result(),
                          say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""


def test_bash_append_exempts(tmp_path):
    tp = write(tmp_path, [user("go"), tool("Bash", command="echo hi >> notes.md"), result(),
                          say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""


def test_unrelated_bash_does_not_exempt(tmp_path):
    tp = write(tmp_path, [user("go"), tool("Bash", command="date"), result(), say(FAIL_REPLY)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_fails_open(tmp_path):
    assert run(tmp_path, "/nonexistent") == ""


def test_code_fence_only_passes(tmp_path):
    reply = "Here is the log:\n```\nIt has been noted in both personnel files.\n```\nDone."
    tp = write(tmp_path, [user("go"), say(reply)])
    assert run(tmp_path, tp) == ""


@pytest.mark.parametrize("text", [
    "I'll note it in the file.",
    "It will be noted in the file.",
    "It has not been noted in the file.",
    "It hasn't been logged in the journal.",
    "Nothing has been recorded.",
    "It is not logged in the ledger.",
])
def test_negated_or_future_passes_find_claim(text):
    assert find_claim(text) is None


@pytest.mark.parametrize("text", [
    "It has been noted in both personnel files.",
    "I've logged it in the journal.",
    "I have recorded this in your notes.",
    "It has been filed to the records.",
    "Noted it in the ledger.",
    "I logged it to the personnel log.",
])
def test_claims_detected(text):
    assert find_claim(text) is not None


@pytest.mark.parametrize("text", [
    "I noted the build failed twice before it went green.",
    "I've written a reply below for you to send.",
    "I filed that away as a lesson.",
])
def test_observations_without_a_place_pass(text):
    assert find_claim(text) is None


def test_github_mcp_write_exempts(tmp_path):
    tp = write(tmp_path, [user("log it"), tool("mcp__github__issue_write", method="create"), result(),
                          say("I've logged it in the issue tracker.")])
    assert run(tmp_path, tp) == ""


@pytest.mark.parametrize("cmd", ["echo memory journal append", "grep append notes.txt"])
def test_bare_words_in_bash_do_not_exempt(tmp_path, cmd):
    tp = write(tmp_path, [user("log it"), tool("Bash", command=cmd), result(),
                          say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


@pytest.mark.parametrize("cmd", ["bin/journal-append.sh x", "echo x >> notes.md", "gh issue create -F f"])
def test_write_shaped_bash_exempts(tmp_path, cmd):
    tp = write(tmp_path, [user("log it"), tool("Bash", command=cmd), result(),
                          say("I've logged it in the journal.")])
    assert run(tmp_path, tp) == ""


@pytest.mark.parametrize("text", [
    "I logged in to the server and checked the log.",
    "I noted to Mike that the log file was fine.",
    "I have been logged in to the dashboard all day.",
])
def test_login_and_remarks_are_not_claims(text):
    assert find_claim(text) is None


@pytest.mark.parametrize("name,inp", [
    ("mcp__github__get_file_contents", {}),
    ("mcp__github__search_code", {}),
    ("mcp__amos-tools__memory", {"action": "recall"}),
    ("mcp__amos-tools__taskboard", {"action": "list"}),
])
def test_read_only_mcp_does_not_exempt(tmp_path, name, inp):
    tp = write(tmp_path, [user("log it"), tool(name, **inp), result(),
                          say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_memory_write_action_exempts(tmp_path):
    tp = write(tmp_path, [user("log it"), tool("mcp__amos-tools__memory", action="write"), result(),
                          say("I've logged it in the journal.")])
    assert run(tmp_path, tp) == ""


def test_memory_call_without_action_is_not_a_write(tmp_path):
    tp = write(tmp_path, [user("log it"), tool("mcp__amos-tools__memory", query="x"), result(),
                          say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_passive_reported_speech_is_not_a_claim():
    assert find_claim("It has been noted to Mike that the log file was fine.") is None
    assert find_claim("It has been filed to the records.")


def test_quoted_redirect_in_grep_does_not_exempt(tmp_path):
    tp = write(tmp_path, [user("log it"), tool("Bash", command="grep -n '>>' notes.sh"), result(),
                          say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_append_to_dev_null_does_not_exempt(tmp_path):
    tp = write(tmp_path, [user("log it"), tool("Bash", command="make check >> /dev/null"), result(),
                          say("I've logged it in the journal.")])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_off_switch(tmp_path):
    tp = write(tmp_path, [user("the personnel files?"), say(FAIL_REPLY)])
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"),
           "RECORD_CLAIM_OFF": "1"}
    r = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"session_id": "s", "transcript_path": str(tp)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.stdout.strip() == ""


def test_fails_open_on_malformed_input(tmp_path):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    for stdin in ("", "not json", "[]", "null"):
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                           text=True, env=env, timeout=60)
        assert r.returncode == 0 and r.stdout.strip() == ""
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n\x00\xff\n")
    assert run(tmp_path, bad) == ""


def test_fails_open_when_marker_unwritable(tmp_path):
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, [user("the personnel files?"), say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""


def test_marker_lands_under_hook_name(tmp_path):
    tp = write(tmp_path, [user("the personnel files?", uuid="u1"), say(FAIL_REPLY)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert (tmp_path / "state" / "stop-record-claim" / "s1.json").exists()



@pytest.mark.parametrize("name,inp", [
    ("mcp__tools__memory", {"action": "recent"}),
    ("mcp__tools__memory", {"action": "facts"}),
    ("mcp__tools__workspace", {"action": "config"}),
    ("mcp__tools__vault", {"action": "pull"}),
])
def test_package_read_actions_do_not_exempt(tmp_path, name, inp):
    tp = write(tmp_path, [user("note it"), tool(name, **inp), result(), say(FAIL_REPLY)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


@pytest.mark.parametrize("name,inp", [
    ("mcp__tools__taskboard", {"action": "add"}),
    ("mcp__tools__graph", {"action": "add_entity"}),
    ("mcp__tools__memory", {"action": "remember"}),
])
def test_package_write_actions_exempt(tmp_path, name, inp):
    tp = write(tmp_path, [user("note it"), tool(name, **inp), result(), say(FAIL_REPLY)])
    assert run(tmp_path, tp) == ""
