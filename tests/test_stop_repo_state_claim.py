"""Tests for system/hooks/stop-repo-state-claim.py.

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
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-repo-state-claim.py"

_spec = importlib.util.spec_from_file_location("stop_repo_state_claim", HOOK)
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

PAD = " The rest of this reply is ordinary prose with enough words."

DETECT = [
    ("The tools repo is a fresh one-commit repo as of creation." + PAD, "fresh one-commit repo"),
    ("The mirror is a single-commit history on main today." + PAD, "single-commit history"),
    ("The vault repo has 5 commits on main right now." + PAD, "repo has 5 commits"),
    ("The fork repo has five commits since the squash." + PAD, "repo has five commits"),
    ("Our tooling repo is only 3 commits old now." + PAD, "repo is only 3 commits"),
    ("The history was squashed to one commit yesterday." + PAD, "squashed to one commit"),
    ("The fresh 1-commit repo was created this morning." + PAD, "fresh 1-commit repo"),
    ("That project is a 4-commit repo with clean history." + PAD, "4-commit repo"),
    ("There is only one commit on it so far, the initial one." + PAD, "only one commit"),
]

NO_DETECT = [
    # the bare column name is not a claim about repo history
    "The table shows the commit count column for each repo in the workspace today.",
    # a quote line is a quote, not a claim
    "Quoting the old reply:\n> the tools repo is a fresh one-commit repo\nThat was wrong, so I measured it.",
    # a code fence is code
    "Here is the log:\n```\nthe tools repo is a fresh one-commit repo\n```\nThe rest of the reply is fine.",
    # inline code is stripped as well
    "The output was `fresh one-commit repo` in the tool result, which I did read here.",
    # short replies are skipped
    "fresh one-commit repo",
    "Only one commit.",
    # branch or PR size is not a repo-history claim
    "The branch is only one commit ahead of the base, so the merge is trivial here today.",
    "The fix is only 2 commits behind main, so a rebase is quick and safe today.",
    # no claim at all
    "I merged the PR and the tests passed on the desktop this morning.",
    "The pull request has two reviewers and one approval from the maintainers today.",
]


@pytest.mark.parametrize("reply,snippet", DETECT)
def test_detects(reply, snippet):
    assert rs.find_repo_state_claim(reply) == snippet


@pytest.mark.parametrize("reply", NO_DETECT)
def test_not_detected(reply):
    assert rs.find_repo_state_claim(reply) is None


def test_reason_names_snippet_and_a_measuring_command():
    r = rs.build_reason("repo has 5 commits")
    assert r.startswith('repo state check: the reply states "repo has 5 commits".')
    assert "rev-list --count" in r and "drop the claim" in r


# ------------------------------------------------------------------ transcripts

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


def run(tmp_path, tp, sid="s1", stdin=None, **extra_env):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"), **extra_env}
    if "STOP_REPO_STATE_CHECK_OFF" not in extra_env:
        env.pop("STOP_REPO_STATE_CHECK_OFF", None)
    if stdin is None:
        stdin = json.dumps({"session_id": sid, "transcript_path": str(tp)})
    r = subprocess.run([sys.executable, str(HOOK)], input=stdin,
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0
    return r.stdout.strip()


WRONG = "The tools repo is a fresh one-commit repo and v0.1.4 runs on it now."


def test_blocks_then_once_per_turn(tmp_path):
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG)])
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert "fresh one-commit repo" in out["reason"]
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG),
                          user("and now?", uuid="u2"), say(WRONG)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_rewritten_reply_after_feedback_passes(tmp_path):
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG),
                          user("Stop hook feedback:\nrepo state check: ...", uuid="f1"),
                          say("The tools repo has the v0.1.4 tag and the tests pass on main today.")])
    assert run(tmp_path, tp) == ""


def test_clean_reply_passes(tmp_path):
    tp = write(tmp_path, [user("status?"), say("The deploy is healthy and the tests pass on main.")])
    assert run(tmp_path, tp) == ""


def test_off_switch(tmp_path):
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp, STOP_REPO_STATE_CHECK_OFF="1") == ""


def test_fails_open(tmp_path):
    assert run(tmp_path, tmp_path / "missing.jsonl") == ""
    assert run(tmp_path, None, stdin="not json") == ""
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp) == ""
