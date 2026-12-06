"""Tests for system/hooks/stop-count-check.py.

The detection tests call the hook's functions; the hook tests run the real
script with the JSON Claude Code sends a Stop hook, against a temp transcript.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-count-check.py"

_spec = importlib.util.spec_from_file_location("stop_count_check", HOOK)
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)
find_count_claim = cc.find_count_claim
build_reason = cc.build_reason


def user(text, uuid=None):
    ev = {"type": "user", "message": {"role": "user", "content": text}}
    if uuid:
        ev["uuid"] = uuid
    return ev


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def write(tmp_path, events):
    tp = tmp_path / "transcript.jsonl"
    tp.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return tp


PAD = " The rest of this reply is ordinary prose with enough words."

FLAG = [
    ("Four claims checked:\n- one\n- two\n- three\n- four\n- five" + PAD,
     'line says "Four claims checked" but the list below it has 5 items'),
    ("Three changes from round 1:\n- the only change listed" + PAD,
     'line says "Three changes from round 1" but the list below it has 1 item'),
    ("12 rows closed:\n" + "\n".join(f"{i}. row {i}" for i in range(1, 12)) + PAD,
     'line says "12 rows closed" but the list below it has 11 items'),
    ("Four claims checked\n\n* one\n* two\n* three\n* four\n* five" + PAD,
     'line says "Four claims checked" but the list below it has 5 items'),
    ("Two changes landed:\n1) first\n2) second\n3) third" + PAD,
     'line says "Two changes landed" but the list below it has 3 items'),
]

NO_FLAG = [
    # matching count
    "Four claims checked:\n- one\n- two\n- three\n- four" + PAD,
    # no list at all
    "Four claims checked and every one of them passed the review today." + PAD,
    # colon but no list
    "Four claims checked:" + PAD,
    # "Top 3 items" is a ranking, not a count of the list
    "Top 3 items:\n- a\n- b\n- c\n- d\n- e" + PAD,
    # "N of M" is a ratio
    "2 of 5 passed:\n- one\n- two" + PAD,
    # count inside a code fence is stripped
    "Here is the output:\n```\nFour claims checked:\n- a\n- b\n- c\n- d\n- e\n```" + PAD,
    # quoted line is skipped
    "> Four claims checked:\n> - a\n> - b\n> - c\n> - d\n> - e" + PAD,
    # nested sub-bullets do not change the count
    "Three changes:\n- a\n  - detail\n  - detail\n- b\n- c" + PAD,
    # a numbered item's continuation line does not end the list
    "Two changes:\n1. first\n   more about first\n2. second" + PAD,
    # "at least" is a bound
    "At least three changes:\n- one" + PAD,
    # a list that resumes after a blank line is ambiguous: skipped
    "Four claims checked:\n- a\n- b\n\n- c\n- d" + PAD,
    # "one of" is a pronoun
    "One of these changes is wrong:\n- a\n- b" + PAD,
]


def run(tmp_path, tp, sid="s1", **extra):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    env.pop("COUNT_CHECK_OFF", None)
    payload = {"session_id": sid, "transcript_path": str(tp), **extra}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return r.stdout.strip()


@pytest.mark.parametrize("reply,desc", FLAG)
def test_flags_mismatch(reply, desc):
    assert find_count_claim(reply) == desc


@pytest.mark.parametrize("reply", NO_FLAG)
def test_does_not_flag(reply):
    assert find_count_claim(reply) is None


def test_short_reply_skipped():
    assert find_count_claim("Four claims:\n- a\n- b") is None


def test_build_reason_wording():
    r = build_reason('line says "Four claims checked" but the list below it has 5 items')
    assert r.startswith('count check: line says "Four claims checked" but the list below it has 5 items. ')
    assert r.endswith("Then send.")


def test_blocks_then_once_per_turn(tmp_path):
    reply = FLAG[0][0]
    tp = write(tmp_path, [user("status?", uuid="u1"), say(reply)])
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert "count check: " in out["reason"]
    assert '"Four claims checked"' in out["reason"]
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, [user("status?", uuid="u1"), say(reply),
                          user("and now?", uuid="u2"), say(reply)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert run(tmp_path, tp) == ""


def test_matching_reply_passes_through(tmp_path):
    tp = write(tmp_path, [user("go"), say(NO_FLAG[0])])
    assert run(tmp_path, tp) == ""


def test_off_switch(tmp_path):
    tp = write(tmp_path, [user("go"), say(FLAG[0][0])])
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"),
           "COUNT_CHECK_OFF": "1"}
    r = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"session_id": "s", "transcript_path": str(tp)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.stdout.strip() == ""


def test_fails_open_missing_transcript(tmp_path):
    assert run(tmp_path, tmp_path / "missing.jsonl") == ""
    assert run(tmp_path, "") == ""


def test_fails_open_when_marker_unwritable(tmp_path):
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, [user("status?"), say(FLAG[0][0])])
    assert run(tmp_path, tp) == ""


def test_fails_open_on_malformed_input(tmp_path):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    for stdin in ("", "not json", "[]", "null"):
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                           text=True, env=env, timeout=60)
        assert r.returncode == 0 and r.stdout.strip() == ""
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n\x00\xff\n")
    assert run(tmp_path, bad) == ""


def test_marker_lands_under_hook_name(tmp_path):
    tp = write(tmp_path, [user("status?", uuid="u1"), say(FLAG[0][0])])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert (tmp_path / "state" / "stop-count-check" / "s1.json").exists()
