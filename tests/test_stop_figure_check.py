"""Tests for system/hooks/stop-figure-check.py.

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
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-figure-check.py"

_spec = importlib.util.spec_from_file_location("stop_figure_check", HOOK)
fc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fc)
find_drift = fc.find_drift
build_reason = fc.build_reason


def user(text, uuid=None):
    ev = {"type": "user", "message": {"role": "user", "content": text}}
    if uuid:
        ev["uuid"] = uuid
    return ev


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def tool(name, tid="t1", **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def write(tmp_path, events):
    tp = tmp_path / "transcript.jsonl"
    tp.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return tp


PAD = " The rest of this reply is ordinary prose with enough words."
SRC_RANGE = "Median 2BR price range is $550k to $780k across the sampled listings."
SRC_RATE = "Effective rate: 1.45% on the outstanding balance."


def result(text, tid="t1"):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text}]}}


def turn(reply, source, uuid="u1"):
    evs = [user("what do the numbers say?", uuid=uuid)]
    if source is not None:
        evs += [tool("Bash", command="x"), result(source)]
    return evs + [say(reply)]


def run(tmp_path, tp, sid="s1", off=False, **extra):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    env.pop("FIGURE_CHECK_OFF", None)
    if off:
        env["FIGURE_CHECK_OFF"] = "1"
    payload = {"session_id": sid, "transcript_path": str(tp), **extra}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return r.stdout.strip()


# ---------------------------------------------------------------- detection

def test_flags_range_endpoint():
    got = find_drift("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE)
    assert got == ("$550k to $800k", "$780k")


def test_flags_range_variants():
    assert find_drift("Expect $550k-$800k for a 2BR." + PAD, SRC_RANGE)
    assert find_drift("Expect $550k–$800k for a 2BR." + PAD, SRC_RANGE)
    assert find_drift("Expect $550-800k for a 2BR." + PAD, SRC_RANGE)
    assert find_drift("Expect $0.55 to $0.8 million for a 2BR." + PAD, SRC_RANGE)
    assert find_drift("Expect $550,000 to $800,000 for a 2BR." + PAD, SRC_RANGE)


def test_flags_rate():
    got = find_drift("The effective rate is roughly 1.5% on that balance." + PAD, SRC_RATE)
    assert got == ("roughly 1.5%", "1.45%")


def test_flags_unhedged_and_whole_number_rate():
    assert find_drift("The effective rate is 1.5% on that balance." + PAD, SRC_RATE)
    assert find_drift("The effective rate is about 1% on that balance." + PAD, SRC_RATE)


@pytest.mark.parametrize("reply,source", [
    # exact digits copied
    ("A 2BR runs $550k to $780k in this market." + PAD, SRC_RANGE),
    ("A 2BR runs $550,000 to $780,000 in this market." + PAD, SRC_RANGE),
    ("The effective rate is 1.45% on that balance." + PAD, SRC_RATE),
    ("The effective rate is roughly 1.45% on that balance." + PAD, SRC_RATE),
    # no source numbers at all
    ("A 2BR runs $550k to $800k in this market." + PAD, "no numbers here"),
    ("A 2BR runs $550k to $800k in this market." + PAD, ""),
    # own-labelled number
    ("My planning range: $550k to $800k for a 2BR." + PAD, SRC_RANGE),
    ("I assume roughly 1.5% on that balance." + PAD, SRC_RATE),
    ("Rounded to roughly 1.5%, the rate is fine." + PAD, SRC_RATE),
    # unrelated to any source figure
    ("Rent runs $2k to $3k a month." + PAD, SRC_RANGE),
    ("Growth is roughly 12% a year." + PAD, SRC_RATE),
    # reply is more precise than the source, not less
    ("The effective rate is 1.452% on that balance." + PAD, SRC_RATE),
    # the rounded value is itself in the source
    ("The rate is roughly 1.5% now." + PAD, SRC_RATE + " Last year it was 1.5%."),
    # the range is the source's own, in another unit
    ("A 2BR runs $550k to $780k." + PAD, "range 550,000 to 780,000"),
])
def test_does_not_flag(reply, source):
    assert find_drift(reply, source) is None


def test_own_label_is_per_sentence():
    # the label is in another sentence, so it does not excuse this figure
    reply = "I assume nothing about the market. A 2BR runs $550k to $800k here." + PAD
    assert find_drift(reply, SRC_RANGE)


def test_code_and_urls_stripped():
    reply = "Here is the output: `$550k to $800k` and nothing else about prices today."
    assert find_drift(reply, SRC_RANGE) is None


def test_short_reply_skipped():
    assert find_drift("Budget is $550k to $800k for 2BR", SRC_RANGE) is None


def test_build_reason_wording():
    r = build_reason("$550k to $800k", "$780k")
    assert r.startswith('figure check: the reply says "$550k to $800k" but this turn\'s '
                        'tool results say "$780k". ')
    assert "Use the source's exact digits" in r
    assert r.endswith("say so in one line.")


# ---------------------------------------------------------------- hook

def test_blocks_range_then_once_per_turn(tmp_path):
    tp = write(tmp_path, turn("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE))
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert 'the reply says "$550k to $800k"' in out["reason"]
    assert 'tool results say "$780k"' in out["reason"]
    assert run(tmp_path, tp) == ""  # marker: same turn
    evs = turn("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE) + \
        turn("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE, uuid="u2")
    tp = write(tmp_path, evs)
    assert json.loads(run(tmp_path, tp))["decision"] == "block"  # new turn
    assert run(tmp_path, tp) == ""


def test_blocks_rate(tmp_path):
    tp = write(tmp_path, turn("The effective rate is roughly 1.5% on that balance." + PAD, SRC_RATE))
    out = json.loads(run(tmp_path, tp))
    assert 'the reply says "roughly 1.5%"' in out["reason"]
    assert 'tool results say "1.45%"' in out["reason"]


def test_only_current_turn_tool_results_count(tmp_path):
    evs = [user("earlier", uuid="u0"), tool("Bash", command="x"), result(SRC_RANGE),
           say("Noted the earlier listing prices for you."),
           user("and now?", uuid="u1"), say("A 2BR runs $550k to $800k in this market." + PAD)]
    assert run(tmp_path, write(tmp_path, evs)) == ""


def test_exact_digits_pass_through(tmp_path):
    tp = write(tmp_path, turn("A 2BR runs $550k to $780k in this market." + PAD, SRC_RANGE))
    assert run(tmp_path, tp) == ""


def test_no_tool_results_pass_through(tmp_path):
    tp = write(tmp_path, turn("A 2BR runs $550k to $800k in this market." + PAD, None))
    assert run(tmp_path, tp) == ""


def test_own_label_passes_through(tmp_path):
    tp = write(tmp_path, turn("My planning range: $550k to $800k for a 2BR." + PAD, SRC_RANGE))
    assert run(tmp_path, tp) == ""


def test_seven_word_reply_passes_through(tmp_path):
    tp = write(tmp_path, turn("Budget is $550k to $800k for 2BR", SRC_RANGE))
    assert run(tmp_path, tp) == ""


def test_off_switch(tmp_path):
    tp = write(tmp_path, turn("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE))
    assert run(tmp_path, tp, off=True) == ""


def test_fails_open_on_malformed_input(tmp_path):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state")}
    for stdin in ("", "not json", "[]", "null"):
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                           text=True, env=env, timeout=60)
        assert r.returncode == 0 and r.stdout.strip() == ""
    assert run(tmp_path, tmp_path / "missing.jsonl") == ""
    assert run(tmp_path, "") == ""
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n\x00\xff\n")
    assert run(tmp_path, bad) == ""


def test_fails_open_when_marker_unwritable(tmp_path):
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, turn("A 2BR runs $550k to $800k in this market." + PAD, SRC_RANGE))
    assert run(tmp_path, tp) == ""
