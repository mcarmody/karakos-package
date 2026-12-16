"""bin/ask.py: non-blocking asks. Discord REST and the wake route are stubbed."""
import email.policy
import fcntl
import importlib.util
import io
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(params=[None, "state/asks"], ids=["state-unset", "state-set"])
def ask(request, tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("OWNER_DISCORD_ID", "1001")
    monkeypatch.delenv("ASK_EXTRA_OWNER_IDS", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channels.json").write_text(
        json.dumps({"channels": {"main": {"id": "555"}}}))
    if request.param:
        (tmp_path / "config" / "asks.json").write_text(
            json.dumps({"state_dir": request.param}))
    spec = importlib.util.spec_from_file_location("ask_mod", ROOT / "bin" / "ask.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.calls, m.wakes, m.reactions = [], [], {}
    m.msg_status = m.reaction_status = 200   # status for the message read and the reaction-users read
    m.real_discord = m.discord            # the tests for discord() itself call the real one

    def fake_discord(method, path, body=None):
        m.calls.append((method, path, body))
        if method == "POST":
            return 200, {"id": "900"}
        if method == "GET" and "/reactions/" in path:
            if m.reaction_status != 200:
                return m.reaction_status, None
            idx = next((i for i, e in enumerate(m.NUMBER_EMOJI)
                        if m.urllib.parse.quote(e) in path), -1)
            # a user is an id, or a dict when a test needs a bot flag
            return 200, [u if isinstance(u, dict) else {"id": u} for u in m.reactions.get(idx, [])]
        if method == "GET":
            if m.msg_status != 200:
                return m.msg_status, None
            # the bot seeds each option, so count = users + the bot's own reaction
            return 200, {"id": "900", "reactions": [
                {"emoji": {"name": m.NUMBER_EMOJI[i]}, "count": len(us) + 1, "me": True}
                for i, us in m.reactions.items()]}
        return 200, {}

    monkeypatch.setattr(m, "discord", fake_discord)
    monkeypatch.setattr(m, "wake", lambda a: (m.wakes.append(a["id"]) or True))
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    return m


def spec(**over):
    s = {"channel": "main", "title": "T", "problem": "P",
         "options": [{"label": "A", "rationale": "ra"}, {"label": "B"}],
         "recommendation": 1, "on_answer": {"type": "poke", "agent": "main"}}
    s.update(over)
    return s


def post(ask, tmp_path, **over):
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(spec(**over)))
    return ask.cmd_post(str(f))


@pytest.mark.parametrize("over,needle", [
    ({"options": [{"label": "A"}]}, "options"),
    ({"options": [{"label": str(i)} for i in range(10)]}, "options"),
    ({"recommendation": 5}, "index"),
    ({"recommendation": None}, "no_recommendation"),
    ({"on_answer": "poke"}, "on_answer"),
])
def test_validate_refuses_each_case_distinctly(ask, over, needle):
    with pytest.raises(ask.AskError, match=needle):
        ask.validate(spec(**over))


def test_null_recommendation_with_reason_ok(ask):
    ask.validate(spec(recommendation=None, no_recommendation="coin flip"))
    a = ask.post(spec(recommendation=None, no_recommendation="Only the owner knows."))
    assert {"name": "No recommendation", "value": "Only the owner knows."} in a["embed"]["fields"]


def test_null_recommendation_without_reason_rejected(ask):
    with pytest.raises(ask.SpecError, match="no_recommendation"):
        ask.validate(spec(recommendation=None))
    with pytest.raises(ask.SpecError, match="no_recommendation"):
        ask.validate(spec(recommendation=None, no_recommendation="   "))


def test_embed_marks_recommended_and_recolours(ask, tmp_path):
    aid = post(ask, tmp_path)
    a = ask.load(aid)
    e = ask.build_embed(a)
    assert e["color"] == ask.BLUE
    assert any("(recommended)" in f["name"] and f["name"].startswith(ask.NUMBER_EMOJI[1]) for f in e["fields"])
    assert ask.cmd_answer(aid, 0, "1001") == "answered"
    assert ask.build_embed(ask.load(aid))["color"] == ask.GREEN
    aid2 = post(ask, tmp_path)
    ask.close(aid2, "cancelled", "nah")
    assert ask.build_embed(ask.load(aid2))["color"] == ask.GREY


def test_owner_answer_fires_once_second_refused_nonowner_ignored(ask, tmp_path):
    aid = post(ask, tmp_path)
    assert ask.cmd_answer(aid, 0, "2002") == "ignored"
    assert ask.load(aid)["status"] == "pending"
    assert ask.cmd_answer(aid, 1, "1001") == "answered"
    assert ask.cmd_answer(aid, 0, "1001") == "already"
    assert ask.wakes == [aid]
    assert ask.load(aid)["answer"]["label"] == "B" and ask.load(aid)["wake"] == "sent"


def test_concurrent_answers_first_wins(ask, tmp_path):
    aid = post(ask, tmp_path)
    out = []
    ts = [threading.Thread(target=lambda i=i: out.append(ask.cmd_answer(aid, i % 2, "1001")))
          for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out.count("answered") == 1 and len(ask.wakes) == 1


def test_failed_wake_is_retried_by_poll(ask, tmp_path, monkeypatch):
    aid = post(ask, tmp_path)
    monkeypatch.setattr(ask, "wake", lambda a: False)
    ask.cmd_answer(aid, 0, "1001")
    assert ask.load(aid)["wake"] == "wake_failed"
    monkeypatch.setattr(ask, "wake", lambda a: (ask.wakes.append(a["id"]) or True))
    ask.cmd_poll()
    assert ask.load(aid)["wake"] == "sent" and ask.wakes == [aid]


def test_reaction_poll_first_owner_wins_nonowner_ignored(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.reactions = {0: ["2002"], 1: ["1001"]}
    ask.cmd_poll()
    a = ask.load(aid)
    assert a["status"] == "answered" and a["answer"]["index"] == 1


def test_poll_first_principal_wins_ignoring_bot_and_strangers(ask, tmp_path, monkeypatch, hooks):
    # 2002 is an owner, but the may_answer hook lets only 1001 answer this ask
    monkeypatch.setenv("ASK_EXTRA_OWNER_IDS", "2002")
    hooks["may_answer"] = lambda a, uid: uid == "1001"
    aid = post(ask, tmp_path, options=[{"label": "A"}, {"label": "B"}, {"label": "C"}], recommendation=1)
    ask.reactions = {0: [{"id": "999", "bot": True}, "555", "2002"],   # bot, stranger, refused owner
                     1: ["555", "1001"],                              # the answer
                     2: ["1001"]}                                     # a later reaction loses
    assert ask.poll()["answered"] == 1
    a = ask.load(aid)
    assert a["status"] == "answered" and a["answer"]["index"] == 1 and a["answer"]["by_id"] == "1001"


def test_poll_ignores_non_principals_only(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.reactions = {0: [{"id": "999", "bot": True}, "555"]}
    assert ask.poll()["pending"] == 1
    assert ask.load(aid)["status"] == "pending"


def test_one_bad_ask_does_not_stop_the_loop(ask, tmp_path, monkeypatch):
    post(ask, tmp_path)
    post(ask, tmp_path)
    real = ask._poll_one
    seen = []

    def boom(a, now):
        seen.append(a["id"])
        if len(seen) == 1:
            raise RuntimeError("x")
        return real(a, now)
    monkeypatch.setattr(ask, "_poll_one", boom)
    assert ask.poll()["errors"] == 1 and len(seen) == 2
    assert "error" in ask.LOG.read_text()


def test_message_deleted_marks_expired(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.msg_status = 404
    n = len(ask.calls)
    assert ask.poll()["expired"] == 1
    a = ask.load(aid)
    assert a["status"] == "expired" and a["note"] == "message deleted"
    assert not [c for c in ask.calls[n:] if c[0] == "PATCH"]     # no embed edit to the gone message


def test_poll_cli_prints_one_json_summary_line(ask, tmp_path, capsys):
    aid = post(ask, tmp_path)
    assert ask.main(["poll"]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert list(json.loads(out)) == ["answered", "expired", "pending", "errors"]
    assert json.loads(out) == {"answered": 0, "expired": 0, "pending": 1, "errors": 0}
    assert ask.load(aid)["status"] == "pending"


def test_bot_only_reactions_make_no_users_call(ask, tmp_path):
    post(ask, tmp_path)
    ask.reactions = {0: [], 1: []}                  # only the bot's own seed reaction
    ask.calls.clear()
    assert ask.poll()["pending"] == 1
    assert [c for c in ask.calls if "/reactions/" in c[1]] == []
    assert len(ask.calls) == 1                      # the message read, nothing else


def test_persistent_500_is_an_error_not_pending(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.msg_status = 500
    assert ask.poll()["errors"] == 1
    assert ask.load(aid)["status"] == "pending"


def test_reaction_users_500_is_an_error(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.reactions = {0: [1001]}
    ask.reaction_status = 500
    assert ask.poll()["errors"] == 1
    assert ask.load(aid)["status"] == "pending"


def test_principal_on_option_2_returns_index_1(ask, tmp_path):
    aid = post(ask, tmp_path)
    ask.reactions = {1: [{"id": "999", "bot": True}, 1001]}
    ask.calls.clear()
    assert ask._owner_reaction(ask.load(aid)) == (1, "1001")
    reads = [c[1].split("/reactions/")[1].split("?")[0] for c in ask.calls if "/reactions/" in c[1]]
    assert reads == [urllib.parse.quote(ask.NUMBER_EMOJI[1])]


def test_poll_leaves_button_asks_pending_but_expires_them(ask, tmp_path):
    aid = post(ask, tmp_path, ui="buttons")
    ask.calls.clear()
    assert ask.poll()["pending"] == 1 and ask.calls == []      # no message or reaction reads
    _edit(ask, aid, expires_at=1)
    assert ask.poll()["expired"] == 1
    assert [c for c in ask.calls if c[0] == "PATCH"][-1][2]["components"] == []


def test_wake_message_id_match_answers_only_that_ask(ask, tmp_path):
    aid = post(ask, tmp_path)                       # posted with message id 900
    other = post(ask, tmp_path)
    _edit(ask, other, message_id="other-msg")
    ask.reactions = {0: [1001]}
    ask.calls.clear()
    assert ask.main(["poll", "--message-id", "900"]) == 0
    assert ask.load(aid)["status"] == "answered"
    assert ask.load(other)["status"] == "pending"
    assert not any("other-msg" in c[1] for c in ask.calls)     # not polled


def test_wake_message_id_no_match_exits_3(ask, tmp_path):
    post(ask, tmp_path)
    ask.calls.clear()
    assert ask.main(["poll", "--message-id", "nope"]) == 3
    assert ask.calls == []                          # no REST for an unknown message


def test_wake_message_id_held_lock_times_out_and_exits_0(ask, tmp_path, monkeypatch):
    aid = post(ask, tmp_path)
    monkeypatch.setattr(ask, "POLL_LOCK_TIMEOUT_S", 0.5)
    ask.calls.clear()
    held = open(ask.ask_dir() / f"{aid}.lock", "w")
    fcntl.flock(held, fcntl.LOCK_EX)
    t0 = time.monotonic()
    try:
        assert ask.main(["poll", "--message-id", "900"]) == 0
    finally:
        held.close()
    assert 0.4 <= time.monotonic() - t0 < 5
    assert ask.calls == []
    assert ask.load(aid)["status"] == "pending"
    assert "poll-message-locked" in ask.LOG.read_text()


def test_watch_max_loops_makes_no_poll_call_when_nothing_pending(ask, monkeypatch):
    polls = []
    monkeypatch.setattr(ask, "poll", lambda: polls.append(1))
    ask.cmd_watch(max_loops=3)
    assert polls == []


def test_cancel_resolve_expiry(ask, tmp_path):
    a1, a2, a3 = (post(ask, tmp_path) for _ in range(3))
    ask.close(a1, "cancelled", "x")
    ask.close(a2, "resolved", "settled elsewhere")
    d = ask.load(a3)
    d["expires_at"] = 1
    ask.save(d)                      # expired while the process was down
    ask.cmd_poll()
    assert [ask.load(i)["status"] for i in (a1, a2, a3)] == ["cancelled", "resolved", "expired"]
    with pytest.raises(ask.AskError):
        ask.close(a1, "cancelled", "again")


def test_custom_id_round_trip_and_blocking_ids_untouched(ask, tmp_path):
    aid = post(ask, tmp_path)
    cid = ask.components(ask.load(aid))[0]["components"][1]["custom_id"]
    assert cid == f"kask2:{aid}:1"
    import sys
    sys.path.insert(0, str(ROOT / "bin"))
    import ask_handler
    assert ask_handler.parse_custom_id(cid) is None
    assert ask_handler.parse_custom_id(ask_handler.CUSTOM_ID_PREFIX + ":abc:1") is not None


def test_ask_poll_job_registered():
    import sys
    sys.path.insert(0, str(ROOT / "lib"))
    import job_registry
    assert "ask-poll" in {j.name for j in job_registry.BUILTIN}


def _stored(ask, ask_id):
    return json.loads((ask.ask_dir() / f"{ask_id}.json").read_text())


def test_missing_on_answer_defaults_to_poking_the_asking_agent(ask, tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_AGENT", "helper")
    f = tmp_path / "spec.json"
    s = spec()
    del s["on_answer"]
    f.write_text(json.dumps(s))
    ask_id = ask.cmd_post(str(f))
    assert _stored(ask, ask_id)["on_answer"] == {"type": "poke", "agent": "helper"}


def test_explicit_on_answer_is_kept(ask, tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_AGENT", "helper")
    ask_id = post(ask, tmp_path, on_answer={"type": "buzz", "shard": "main"})
    assert _stored(ask, ask_id)["on_answer"] == {"type": "buzz", "shard": "main"}


def test_missing_on_answer_without_an_agent_is_still_an_error(ask, tmp_path, monkeypatch):
    for k in ("KARAKOS_AGENT", "KARAKOS_SHARD"):
        monkeypatch.delenv(k, raising=False)
    s = spec()
    del s["on_answer"]
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(s))
    with pytest.raises(ask.AskError, match="on_answer"):
        ask.cmd_post(str(f))


def test_owner_id_falls_back_to_config_env(ask, tmp_path, monkeypatch):
    monkeypatch.delenv("OWNER_DISCORD_ID", raising=False)
    (tmp_path / "config" / ".env").write_text("OTHER=1\nOWNER_DISCORD_ID=\"2002\"\nASK_EXTRA_OWNER_IDS=3003, 4004\n")
    assert ask.owner_ids() == {"2002", "3003", "4004"}


def test_process_env_wins_over_config_env(ask, tmp_path):
    (tmp_path / "config" / ".env").write_text("OWNER_DISCORD_ID=2002\n")
    assert ask.owner_ids() == {"1001"}


def test_numeric_channel_id_keeps_its_channel_name_for_the_wake(ask, tmp_path):
    # the wake replies in channel_name; an empty name fell back to the default channel
    for given in ("555", "main"):
        f = tmp_path / "spec.json"
        f.write_text(json.dumps({**spec(), "channel": given}))
        assert _stored(ask, ask.cmd_post(str(f)))["channel_name"] == "main"
    f.write_text(json.dumps({**spec(), "channel": "999"}))
    assert _stored(ask, ask.cmd_post(str(f)))["channel_name"] == ""


# ---- watch -----------------------------------------------------------------------

def test_watch_polls_when_open(ask, tmp_path, monkeypatch):
    post(ask, tmp_path)
    polls = []
    monkeypatch.setattr(ask, "cmd_poll", lambda: polls.append(1))
    ask.cmd_watch(max_loops=2)
    assert len(polls) == 2


def test_watch_idles_when_none_open(ask, monkeypatch):
    polls, sleeps = [], []
    monkeypatch.setattr(ask, "cmd_poll", lambda: polls.append(1))
    monkeypatch.setattr(ask.time, "sleep", sleeps.append)
    ask.cmd_watch(fast=0.5, idle=7.0, max_loops=2)
    assert polls == []
    assert sleeps == [7.0, 7.0]


def test_watch_survives_error(ask, tmp_path, monkeypatch):
    post(ask, tmp_path)
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr(ask, "cmd_poll", boom)
    ask.cmd_watch(max_loops=2)
    assert len(calls) == 2
    assert "watch-error" in ask.LOG.read_text() and "RuntimeError: down" in ask.LOG.read_text()


# ---- notes from a file or stdin ----------------------------------------------------

def test_resolve_note_file(ask, tmp_path):
    aid = post(ask, tmp_path)
    note = tmp_path / "note.txt"
    note.write_text("  settled elsewhere\n", encoding="utf-8")
    assert ask.main(["resolve", aid, "--note-file", str(note)]) == 0
    a = ask.load(aid)
    assert a["status"] == "resolved" and a["note"] == "settled elsewhere"


def test_resolve_note_stdin(ask, tmp_path, monkeypatch):
    aid = post(ask, tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("  from stdin \n"))
    assert ask.main(["resolve", aid, "--note-file", "-"]) == 0
    a = ask.load(aid)
    assert a["status"] == "resolved" and a["note"] == "from stdin"


def test_resolve_empty_note_refused(ask, tmp_path):
    aid = post(ask, tmp_path)
    note = tmp_path / "empty.txt"
    note.write_text("  \n", encoding="utf-8")
    assert ask.main(["resolve", aid, "--note-file", str(note)]) == 1
    assert ask.load(aid)["status"] == "pending"


def test_cancel_note_file(ask, tmp_path):
    aid = post(ask, tmp_path)
    note = tmp_path / "why.txt"
    note.write_text("no longer needed\n", encoding="utf-8")
    assert ask.main(["cancel", aid, "--note-file", str(note)]) == 0
    a = ask.load(aid)
    assert a["status"] == "cancelled" and a["note"] == "no longer needed"


# ---- cancel and resolve ----------------------------------------------------------

def test_cancel_withdraws_pending_and_poll_skips_it(ask, tmp_path):
    a = post(ask, tmp_path)
    assert ask.main(["cancel", a, "--note", "alice withdrew it"]) == 0
    j = ask.load(a)
    assert j["status"] == "cancelled" and j["note"] == "alice withdrew it" and "cancelled_at" in j
    patch = [c for c in ask.calls if c[0] == "PATCH"][-1]
    assert patch[2]["embeds"][0]["color"] == ask.GREY
    ask.reactions = {0: ["1002"]}           # a late answer must not run anything
    assert ask.poll() == {"answered": 0, "expired": 0, "errors": 0, "pending": 0}
    assert ask.cmd_answer(a, 0, "1001") == "closed"
    assert ask.wakes == []


def test_resolve_closes_pending_green_without_answer_key(ask, tmp_path):
    a = post(ask, tmp_path)
    assert ask.main(["resolve", a, "--note", "alice chose 4:45 PM; booked"]) == 0
    j = ask.load(a)
    assert j["status"] == "resolved" and j["note"] == "alice chose 4:45 PM; booked"
    assert "answer" not in j and "resolved_at" in j
    emb = [c for c in ask.calls if c[0] == "PATCH"][-1][2]["embeds"][0]
    assert emb["color"] == ask.GREEN
    assert ("Resolved", "alice chose 4:45 PM; booked") in [(f["name"], f["value"]) for f in emb["fields"]]
    assert emb["footer"]["text"].startswith("Resolved ·")
    assert [x["id"] for x in ask.all_asks() if x["status"] == "pending"] == []


def test_resolve_rejects_empty_note_and_non_pending(ask, tmp_path, capsys):
    a = post(ask, tmp_path)
    for blank in ("", "   "):
        assert ask.main(["resolve", a, "--note", blank]) == 1
    assert "ask: --note-file is empty; resolve needs a note" in capsys.readouterr().err
    assert ask.load(a)["status"] == "pending"
    assert ask.main(["resolve", a, "--note", "done"]) == 0
    capsys.readouterr()
    assert ask.main(["resolve", a, "--note", "again"]) == 1
    assert f"ask: {a} is resolved, not pending" in capsys.readouterr().err
    assert ask.main(["resolve", "ask-nope", "--note", "x"]) == 1
    assert "ask: no such ask: ask-nope" in capsys.readouterr().err


def test_cli_resolve_and_cancel_print_the_id_and_outcome(ask, tmp_path, capsys):
    a = post(ask, tmp_path)
    assert ask.main(["resolve", a, "--note", "x"]) == 0
    assert capsys.readouterr().out.strip() == f"{a} resolved"
    b = post(ask, tmp_path)
    assert ask.main(["cancel", b]) == 0      # a bare cancel still works, with no note
    assert capsys.readouterr().out.strip() == f"{b} cancelled"
    assert ask.load(b)["note"] == ""


def test_resolve_runs_no_option_action_and_no_wake(ask, tmp_path, monkeypatch):
    a = post(ask, tmp_path)
    ran = []
    monkeypatch.setattr(ask.subprocess, "run",
                        lambda argv, **k: ran.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    assert ask.main(["resolve", a, "--note", "settled in chat"]) == 0
    assert ran == [] and ask.wakes == [] and ask.load(a)["status"] == "resolved"


RESOLVED_HOOK = ("import json\n"
                 "def on_resolved(ask, note):\n"
                 "    with open(OUT, 'a') as f:\n"
                 "        f.write(json.dumps([ask['id'], ask['status'], note]) + '\\n')\n")


def test_resolve_fires_on_resolved_with_the_note_after_the_save(ask, tmp_path):
    rec = tmp_path / "resolved.jsonl"
    set_hooks(tmp_path, f"OUT = {str(rec)!r}\n" + RESOLVED_HOOK)
    a = post(ask, tmp_path)
    assert ask.main(["resolve", a, "--note", "alice saved the login"]) == 0
    assert json.loads(rec.read_text()) == [a, "resolved", "alice saved the login"]


def test_a_raising_on_resolved_hook_does_not_undo_the_resolve(ask, tmp_path):
    set_hooks(tmp_path, "def on_resolved(ask, note):\n    raise RuntimeError('hub on fire')\n")
    a = post(ask, tmp_path)
    assert ask.main(["resolve", a, "--note", "done"]) == 0
    assert ask.load(a)["status"] == "resolved"
    assert "on_resolved-error" in ask.LOG.read_text()


def test_cancel_of_an_answered_ask_exits_1(ask, tmp_path, capsys):
    a = post(ask, tmp_path)
    assert ask.cmd_answer(a, 1, "1001") == "answered"
    capsys.readouterr()
    assert ask.main(["cancel", a]) == 1
    assert f"ask: {a} is answered, not pending" in capsys.readouterr().err
    assert ask.load(a)["status"] == "answered"


# ---- one connect retry in discord() ----------------------------------------------

class _Resp:
    status = 200

    def __init__(self, body=b'{"id": "1"}'):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_discord_retries_connect_once(ask, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    sleeps, opened = [], []
    monkeypatch.setattr(ask.time, "sleep", sleeps.append)

    def fake_urlopen(req, timeout=None):
        opened.append(req)
        if len(opened) == 1:
            raise urllib.error.URLError("x")
        return _Resp(b'{"id": "1"}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    status, data = ask.real_discord("POST", "/channels/555/messages", {"content": "hi"})
    assert (status, data) == (200, {"id": "1"})
    assert len(opened) == 2
    assert ask.CONNECT_RETRY_SLEEP_S in sleeps


def test_discord_connect_fails_twice_returns_error(ask, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    opened = []
    monkeypatch.setattr(ask.time, "sleep", lambda s: None)

    def always_down(req, timeout=None):
        opened.append(req)
        raise urllib.error.URLError("x")

    monkeypatch.setattr(urllib.request, "urlopen", always_down)
    status, data = ask.real_discord("GET", "/channels/555/messages/1")
    assert status == 0 and "error" in data
    assert len(opened) == 2


def test_discord_timeout_not_retried(ask, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    opened = []
    monkeypatch.setattr(ask.time, "sleep", lambda s: None)

    def slow(req, timeout=None):
        opened.append(req)
        raise TimeoutError("read timed out")

    monkeypatch.setattr(urllib.request, "urlopen", slow)
    status, data = ask.real_discord("POST", "/channels/555/messages", {"content": "hi"})
    assert status == 0 and "timed out" in data["error"]
    assert len(opened) == 1


def test_state_dir_from_config_moves_the_ask_files(ask, tmp_path):
    (tmp_path / "config" / "asks.json").write_text(json.dumps({"state_dir": "state/asks"}))
    aid = post(ask, tmp_path)
    assert (tmp_path / "state" / "asks" / f"{aid}.json").exists()
    assert not (tmp_path / "data" / "asks" / f"{aid}.json").exists()
    assert ask.load(aid)["id"] == aid


# ---- schema, rendering, edit_open, list, exit codes -------------------------------

def _stored_file(ask, ask_id):
    return ask.ask_dir() / f"{ask_id}.json"


def _edit(ask, ask_id, **fields):
    p = _stored_file(ask, ask_id)
    j = json.loads(p.read_text())
    j.update(fields)
    p.write_text(json.dumps(j))


def test_post_builds_embed_buttons_and_state(ask):
    a = ask.post({**spec(), "mention_owner": True})
    method, path, payload = ask.calls[0]
    assert method == "POST" and path == "/channels/555/messages"
    assert payload["content"] == "<@1001>" and payload["allowed_mentions"] == {"users": ["1001"]}
    assert "flags" not in payload                     # rich embed: SUPPRESS_EMBEDS must not be set
    e = payload["embeds"][0]
    assert e["title"] == "T" and e["description"] == "P"
    assert [f["name"] for f in e["fields"]] == [f"{ask.NUMBER_EMOJI[0]} A", f"{ask.NUMBER_EMOJI[1]} B (recommended)"]
    assert e["fields"][0]["value"] == "ra"
    assert e["footer"]["text"] == f"Press a button to answer · ask {a['id']}"
    assert [c[0] for c in ask.calls].count("PUT") == 2      # one reaction per option
    assert _stored(ask, a["id"])["status"] == "pending" and _stored(ask, a["id"])["message_id"] == "900"


def test_expiry_after_14_days(ask, tmp_path):
    a = post(ask, tmp_path)
    created = time.time() - 15 * 86400
    _edit(ask, a, created_at=created, expires_at=created + 14 * 86400)
    ask.reactions = {0: [1001]}                       # a late answer must not resurrect it
    ask.calls.clear()
    assert ask.poll()["expired"] == 1
    assert ask.all_asks()[0]["status"] == "expired"
    patch = [c for c in ask.calls if c[0] == "PATCH"][0]
    assert patch[2]["embeds"][0]["color"] == ask.GREY


def test_cli_post_prints_id(ask, tmp_path, capsys):
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec()))
    assert ask.main(["post", "--spec", str(f)]) == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("ask-") and ask.all_asks()[0]["id"] == out
    assert ask.main(["list"]) == 0 and out in capsys.readouterr().out


def test_poll_and_list_skip_cancelled(ask, tmp_path, capsys):
    a = ask.post(spec())
    b = ask.post(spec())
    _edit(ask, b["id"], status="cancelled")
    ask.calls.clear()
    assert ask.poll()["pending"] == 1
    assert len(ask.calls) == 1                       # one message read for the one pending ask, no reaction reads
    capsys.readouterr()
    assert ask.main(["list"]) == 0
    out = capsys.readouterr().out
    assert a["id"] in out and b["id"] not in out


def test_valid_index_has_no_no_recommendation_field(ask):
    a = ask.post({**spec(), "recommendation": 0, "no_recommendation": "ignored"})
    assert a["no_recommendation"] == ""
    assert all(f["name"] != "No recommendation" for f in a["embed"]["fields"])


def test_every_closing_edit_clears_components(ask):
    for close in (lambda i: ask.close(i, "cancelled", "n"), lambda i: ask.close(i, "resolved", "n")):
        ask.calls.clear()
        close(ask.post(spec())["id"])
        patch = [c for c in ask.calls if c[0] == "PATCH"][0]
        assert patch[2]["components"] == [] and patch[2]["embeds"]


# ---- the on_close hook: a real hooks file, written per test -----------------------

RECORDING_HOOK = ("def on_close(ask):\n"
                  "    with open(OUT, 'a') as f:\n"
                  "        f.write(ask['id'] + '\\n')\n")
RAISING_HOOK = "def on_close(ask):\n    raise RuntimeError('hub on fire')\n"


class Closed:
    """The ids the on_close hook was called with, one per line in a file the hook appends to."""

    def __init__(self, path):
        self.path = path

    def ids(self):
        return self.path.read_text().split() if self.path.exists() else []

    def clear(self):
        if self.path.exists():
            self.path.unlink()


def _hooks(tmp_path, body):
    """Point config/asks.json `hooks` at a file holding `body`, keeping the other keys."""
    rec = tmp_path / "closed.txt"
    (tmp_path / "hooks.py").write_text(f"OUT = {str(rec)!r}\n" + body)
    cfg_path = tmp_path / "config" / "asks.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    cfg["hooks"] = "hooks.py"
    cfg_path.write_text(json.dumps(cfg))
    return Closed(rec)


def test_answering_a_pending_ask_clears_once(ask, tmp_path):
    closed = _hooks(tmp_path, RECORDING_HOOK)
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 1, "1001") == "answered"
    assert closed.ids() == [a["id"]]     # the answer saves twice; only the first save closes it


def test_cancel_resolve_dismiss_and_expiry_each_clear_once(ask, tmp_path):
    closed = _hooks(tmp_path, RECORDING_HOOK)
    a = ask.post(spec())
    ask.close(a["id"], "cancelled", "n")
    assert closed.ids() == [a["id"]]
    closed.clear()
    b = ask.post(spec())
    ask.close(b["id"], "resolved", "done in chat")
    assert closed.ids() == [b["id"]]
    closed.clear()
    c = ask.post(spec())
    ask.close(c["id"], "dismissed", "Dismissed in the app")
    assert closed.ids() == [c["id"]]
    closed.clear()
    e = ask.post(spec())
    created = time.time() - 15 * 86400
    _edit(ask, e["id"], created_at=created, expires_at=created + 14 * 86400)
    assert ask.poll()["expired"] == 1
    assert closed.ids() == [e["id"]]


def test_posting_or_resaving_does_not_clear(ask, tmp_path):
    closed = _hooks(tmp_path, RECORDING_HOOK)
    a = ask.post(spec())
    assert closed.ids() == []                                   # a new ask has no old file
    ask.save(json.loads(_stored_file(ask, a["id"]).read_text()))
    assert closed.ids() == []                                   # still pending
    ask.close(a["id"], "cancelled", "n")
    closed.clear()
    ask.save(json.loads(_stored_file(ask, a["id"]).read_text()))
    assert closed.ids() == []                                   # already closed


def test_a_bad_status_file_counts_as_no_status(ask, tmp_path):
    closed = _hooks(tmp_path, RECORDING_HOOK)
    a = ask.post(spec())
    closed.clear()
    _stored_file(ask, a["id"]).write_text("{not json")
    ask.save({"id": a["id"], "status": "cancelled"})
    assert closed.ids() == []


def test_a_raising_hook_does_not_stop_the_save(ask, tmp_path):
    _hooks(tmp_path, RAISING_HOOK)
    a = ask.post(spec())
    ask.close(a["id"], "cancelled", "n")
    assert json.loads(_stored_file(ask, a["id"]).read_text())["status"] == "cancelled"
    assert "on_close-error" in ask.LOG.read_text() and "hub on fire" in ask.LOG.read_text()


def test_legacy_open_file_loads_as_pending(ask):
    ask.ask_dir().mkdir(parents=True, exist_ok=True)
    legacy = {"id": "ask-legacy001", "status": "open", "created": 1000.0, "expires": 1000.0 + 86400,
              "channel_id": "555", "channel_name": "main", "title": "T", "problem": "P",
              "options": [{"label": "A", "rationale": ""}, {"label": "B", "rationale": ""}],
              "recommendation": 1, "no_recommendation": "", "on_answer": {"type": "poke", "agent": "main"},
              "message_id": "900", "answer": None, "wake": "pending"}
    (ask.ask_dir() / "ask-legacy001.json").write_text(json.dumps(legacy))
    a = ask.load("ask-legacy001")
    assert a["status"] == "pending"
    assert a["created_at"] == 1000.0 and a["expires_at"] == 1000.0 + 86400
    assert [x["id"] for x in ask.all_asks()] == ["ask-legacy001"]


def test_edit_open_patches_stored_embed_and_keeps_buttons(ask):
    a = ask.post(spec())
    ask.calls.clear()
    assert ask.edit_open(a) is True
    method, path, body = ask.calls[-1]
    assert method == "PATCH" and path == "/channels/555/messages/900"
    assert body["embeds"] == [a["embed"]]
    assert body["components"] and body["components"][0]["components"][0]["custom_id"] == f"kask2:{a['id']}:0"


def test_edit_open_sends_an_edited_embed(ask):
    a = ask.post(spec())
    a["embed"]["title"] = "Edited"
    ask.save(a)
    ask.calls.clear()
    assert ask.edit_open(ask.load(a["id"])) is True
    assert ask.calls[-1][2]["embeds"][0]["title"] == "Edited"


def test_list_line_format_and_all(ask, capsys):
    a = ask.post(spec())
    assert ask.main(["list"]) == 0
    assert capsys.readouterr().out.strip() == f"{a['id']}  #main  0.0h  T  [A | B]"
    ask.close(a["id"], "cancelled", "n")
    assert ask.main(["list"]) == 0 and capsys.readouterr().out == ""
    assert ask.main(["list", "--all"]) == 0
    assert capsys.readouterr().out.strip() == f"{a['id']}  cancelled  #main  0.0h  T  [A | B]"


def test_spec_error_exits_2_and_stores_nothing(ask, tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({**spec(), "options": [{"label": "A"}]}))
    assert ask.main(["post", "--spec", str(f)]) == 2
    assert ask.calls == [] and ask.all_asks() == []


def test_other_errors_exit_1(ask):
    assert ask.main(["resolve", "ask-missing001", "--note", "x"]) == 1


def _merge_asks_config(tmp_path, **keys):
    """Add keys to config/asks.json, keeping any other key (the state-set variant writes one)."""
    cfg = tmp_path / "config" / "asks.json"
    merged = json.loads(cfg.read_text()) if cfg.exists() else {}
    cfg.write_text(json.dumps({**merged, **keys}))


def test_custom_id_prefix_from_config(ask, tmp_path):
    _merge_asks_config(tmp_path, custom_id_prefix="ask")
    a = ask.post(spec())
    assert ask.components(a)[0]["components"][0]["custom_id"] == f"ask:{a['id']}:0"


def test_reactions_ui_posts_reactions_and_no_components(ask, tmp_path):
    _merge_asks_config(tmp_path, default_ui="reactions")
    a = ask.post(spec())
    payload = ask.calls[0][2]
    assert payload["components"] == [] and a["ui"] == "reactions"
    assert payload["embeds"][0]["footer"]["text"] == f"React to answer · ask {a['id']}"
    assert [c[0] for c in ask.calls].count("PUT") == len(a["options"])
    assert ask.components(a) == []


# ---- Discord REST: retries, tokens, channel hook, guild link ------------------------

def _http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://discord.test/api", code, "x", {}, io.BytesIO(body))


@pytest.fixture
def rest(ask, monkeypatch):
    """Scripted urlopen: each call pops the next item (a response, or an exception to raise)."""
    monkeypatch.delenv("DISCORD_BOT_TOKEN_PRIMARY", raising=False)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    sleeps, seq, opened = [], [], []

    def fake_urlopen(req, timeout=None):
        opened.append(req)
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ask.time, "sleep", sleeps.append)

    class Script:
        pass
    s = Script()
    s.seq, s.opened, s.sleeps = seq, opened, sleeps
    return s


def set_hooks(tmp_path, src):
    """Install a hooks module under the workspace, keeping any other keys in config/asks.json."""
    (tmp_path / "hooks").mkdir(exist_ok=True)
    (tmp_path / "hooks" / "ask_hooks.py").write_text(src)
    cfg_path = tmp_path / "config" / "asks.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    cfg["hooks"] = "hooks/ask_hooks.py"
    cfg_path.write_text(json.dumps(cfg))


def test_429_is_retried_then_succeeds(ask, rest):
    rest.seq += [_http_error(429, b'{"retry_after": 3.8}'), _Resp(b'{"ok": 1}')]
    assert ask.real_discord("GET", "/x") == (200, {"ok": 1})
    assert rest.sleeps == [3.8]


def test_429_retry_after_capped_and_gives_up_after_3(ask, rest):
    rest.seq += [_http_error(429, b'{"retry_after": 99}') for _ in range(3)]
    assert ask.real_discord("GET", "/x")[0] == 429
    assert len(rest.opened) == 3 and rest.sleeps == [10.0, 10.0]


def test_connect_failure_is_retried_once_then_succeeds(ask, rest):
    rest.seq += [ask.urllib.error.URLError("handshake timed out"), _Resp(b'{"id": "1"}')]
    assert ask.real_discord("POST", "/channels/555/messages", {"content": "hi"}) == (200, {"id": "1"})
    assert rest.sleeps == [ask.CONNECT_RETRY_SLEEP_S]


def test_connect_failure_twice_raises(ask, rest):
    # Package contract: the failure comes back as (0, {"error": ...}), not as an exception.
    rest.seq += [ask.urllib.error.URLError("handshake timed out")] * 2
    status, data = ask.real_discord("GET", "/x")
    assert status == 0 and "handshake timed out" in data["error"]
    assert len(rest.opened) == 2


def test_read_timeout_on_post_is_not_retried(ask, rest):
    # A response-read timeout may follow a delivered POST: retrying could post a card twice.
    rest.seq += [TimeoutError("The read operation timed out")]
    status, data = ask.real_discord("POST", "/channels/555/messages", {"content": "hi"})
    assert status == 0 and "timed out" in data["error"]
    assert len(rest.opened) == 1


def test_api_multipart_retries_a_429_once(ask, rest):
    rest.seq += [_http_error(429, b'{"retry_after": 0}'), _Resp(b'{"id": "1"}')]
    st, body = ask.discord_multipart("POST", "/channels/C1/messages", {"content": ""},
                                     [{"name": "p.png", "mime": "image/png", "data": b"png"}])
    assert (st, body) == (200, {"id": "1"})
    assert len(rest.opened) == 2
    assert rest.opened[0].data == rest.opened[1].data          # one body, one boundary, both tries
    assert rest.opened[0].get_header("Content-type").startswith("multipart/form-data; boundary=")


def test_multipart_body_parses_back(ask):
    files = [{"name": "p-01.png", "mime": "image/png", "data": b"\x89PNG\r\n--not-a-boundary"},
             {"name": "deck.pdf", "mime": "application/pdf", "data": b"%PDF-1.4"}]
    body, ctype = ask._multipart_body({"content": "", "attachments": []}, files)
    assert ctype.startswith("multipart/form-data; boundary=")
    boundary = ctype.split("boundary=", 1)[1]
    assert len(boundary) == 32
    msg = email.message_from_bytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body,
                                   policy=email.policy.default)
    parts = list(msg.iter_parts())
    names = [p.get_param("name", header="content-disposition") for p in parts]
    assert names == ["payload_json", "files[0]", "files[1]"]
    assert json.loads(parts[0].get_payload(decode=True)) == {"content": "", "attachments": []}
    assert parts[0].get_content_type() == "application/json"
    assert parts[1].get_filename() == "p-01.png" and parts[1].get_content_type() == "image/png"
    assert parts[1].get_payload(decode=True) == files[0]["data"]
    assert parts[2].get_filename() == "deck.pdf" and parts[2].get_payload(decode=True) == files[1]["data"]


def test_multipart_refuses_a_file_name_outside_the_allowed_set(ask, rest):
    with pytest.raises(ask.AskError, match="file name"):
        ask.discord_multipart("POST", "/channels/C1/messages", {}, [{"name": 'a"b.png', "mime": "image/png", "data": b""}])
    assert rest.opened == []


def test_bot_tokens_order_primary_then_token_then_env_file(ask, tmp_path, monkeypatch):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.delenv("DISCORD_BOT_TOKEN_PRIMARY", raising=False)
    (tmp_path / "config" / ".env").write_text("DISCORD_BOT_TOKEN=file-token\n")
    assert ask.bot_tokens("/x") == ["file-token"]
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "env-token")
    assert ask.bot_tokens("/x") == ["env-token"]
    monkeypatch.setenv("DISCORD_BOT_TOKEN_PRIMARY", "primary-token")
    assert ask.bot_tokens("/x") == ["primary-token"]


def test_bot_tokens_hook_list_wins_and_none_falls_back_to_env(ask, tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "env-token")
    set_hooks(tmp_path, "def bot_tokens(path):\n    return ['hook-a', 'hook-b'] if path.startswith('/channels/1') else None\n")
    assert ask.bot_tokens("/channels/1/messages") == ["hook-a", "hook-b"]
    assert ask.bot_tokens("/channels/2/messages") == ["env-token"]


def test_patch_403_with_two_hook_tokens_retries_with_the_second(ask, tmp_path, rest):
    set_hooks(tmp_path, "def bot_tokens(path):\n    return ['t1', 't2']\n")
    rest.seq += [_http_error(403), _Resp(b'{"id": "1"}')]
    assert ask.real_discord("PATCH", "/channels/1/messages/2", {"embeds": []}) == (200, {"id": "1"})
    assert [r.get_header("Authorization") for r in rest.opened] == ["Bot t1", "Bot t2"]


def test_post_403_is_not_retried_with_another_token(ask, tmp_path, rest):
    set_hooks(tmp_path, "def bot_tokens(path):\n    return ['t1', 't2']\n")
    rest.seq += [_http_error(403)]
    assert ask.real_discord("POST", "/channels/1/messages", {"content": "x"})[0] == 403
    assert len(rest.opened) == 1


def test_channel_hook_wins_over_channels_file(ask, tmp_path):
    assert ask.channel_id("main") == "555"
    set_hooks(tmp_path, "def resolve_channel(name):\n    return '777' if name == 'main' else None\n")
    assert ask.channel_id("main") == "777" and ask.channel_id("#main") == "777"


def test_channel_hook_none_falls_back_to_channels_file(ask, tmp_path):
    set_hooks(tmp_path, "def resolve_channel(name):\n    return None\n")
    assert ask.channel_id("main") == "555"
    with pytest.raises(ask.AskError, match="unknown channel"):
        ask.channel_id("nowhere")


def test_cli_post_prints_discord_url_on_stderr(ask, tmp_path, capsys):
    (tmp_path / "config" / "channels.json").write_text(
        json.dumps({"server_id": "2001", "channels": {"main": {"id": "555"}}}))
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec()))
    assert ask.main(["post", "--spec", str(f)]) == 0
    cap = capsys.readouterr()
    assert cap.out.strip().startswith("ask-") and "http" not in cap.out
    assert cap.err.strip() == "url: https://discord.com/channels/2001/555/900"


def test_cli_post_without_server_id_prints_no_url_line(ask, tmp_path, capsys):
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec()))
    assert ask.main(["post", "--spec", str(f)]) == 0
    cap = capsys.readouterr()
    assert cap.out.strip().startswith("ask-") and cap.err == ""


# ---- spec validation: format gate, answer route, options -------------------------------

@pytest.mark.parametrize("bad", [
    {"options": [{"label": "only"}]},
    {"options": [{"label": str(i)} for i in range(10)]},
    {"recommendation": 7},
    {"title": ""},
])
def test_bad_spec_rejected(ask, bad):
    with pytest.raises(ask.AskError):
        ask.post(spec(**bad))
    assert ask.calls == [] and ask.all_asks() == []


@pytest.mark.parametrize("bad,needle", [
    ({"problem": "  "}, "problem"),
    ({"options": [{"label": "only"}]}, "options"),
    ({"options": [{"label": str(i)} for i in range(10)]}, "options"),
    ({"options": [{"label": "A"}, {"label": " "}]}, "label"),
    ({"recommendation": 9}, "recommendation"),
    ({"recommendation": -1}, "recommendation"),
])
def test_cli_post_rejects_format_violations_exit_2(ask, tmp_path, capsys, bad, needle):
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec(**bad)))
    assert ask.main(["post", "--spec", str(f)]) == 2
    assert needle in capsys.readouterr().err
    assert ask.calls == [] and ask.all_asks() == []


def test_cli_post_lists_every_gap(ask, tmp_path, capsys):
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec(problem="", options=[{"label": "x"}], recommendation=4)))
    assert ask.main(["post", "--spec", str(f)]) == 2
    err = capsys.readouterr().err
    assert "ask spec rejected, missing/invalid:" in err
    assert "problem" in err and "options" in err and "recommendation" in err


def test_command_allowlist_enforced(ask, tmp_path):
    _merge_asks_config(tmp_path, allowed_commands=["bin/example-card-hook.py"])
    for argv in (["/bin/rm", "-rf", "x"], ["bin/other.sh"], ["bin/example-card-hook.py-evil"],
                 ["../bin/example-card-hook.py"], []):
        with pytest.raises(ask.SpecError):
            ask.validate(spec(on_answer={"type": "command", "argv": argv}))
    with pytest.raises(ask.SpecError, match="allowed_commands"):
        ask.validate(spec(on_answer={"type": "command", "argv": ["/bin/rm", "-rf", "x"]}))
    with pytest.raises(ask.SpecError, match="allowed_commands"):
        ask.validate(spec(options=[{"label": "A", "action": ["/bin/sh", "-c", "x"]}, {"label": "B"}]))
    ask.validate(spec(on_answer={"type": "command", "argv": ["bin/example-card-hook.py", "approve", "x"]}))
    ask.validate(spec(options=[{"label": "A", "action": ["bin/example-card-hook.py", "approve"]}, {"label": "B"}]))


def test_no_command_accepted_without_allowed_commands(ask, tmp_path):
    with pytest.raises(ask.SpecError, match="none configured"):
        ask.validate(spec(on_answer={"type": "command", "argv": ["bin/example-card-hook.py"]}))


def test_null_recommendation_gap_is_collected_with_others(ask):
    with pytest.raises(ask.SpecError) as e:
        ask.validate(spec(problem="", recommendation=None))
    assert "problem" in str(e.value) and "no_recommendation" in str(e.value)


def test_bare_string_options_are_labels(ask):
    a = ask.post(spec(options=["Yes", "No"], recommendation=0))
    assert [o["label"] for o in a["options"]] == ["Yes", "No"]
    assert a["options"][0]["rationale"] == ""
    assert [f["name"] for f in a["embed"]["fields"]] == [
        f"{ask.NUMBER_EMOJI[0]} Yes (recommended)", f"{ask.NUMBER_EMOJI[1]} No"]


def test_footer_is_stored_and_shown(ask):
    a = ask.post(spec(footer="For the owner · also on your phone"))
    assert a["footer"] == "For the owner · also on your phone"
    assert ask.build_embed(a)["footer"]["text"] == "For the owner · also on your phone"


def test_post_buttons_are_numbered_with_primary_for_the_recommended_only(ask):
    a = ask.post(spec(options=["A", "B", "C"], recommendation=2))
    btns = [b for row in ask.calls[0][2]["components"] for b in row["components"]]
    assert [(b["label"], b["style"]) for b in btns] == [("1. A", 2), ("2. B", 2), ("3. C", 1)]


URL_OPTIONS = [{"label": "Add password", "url": "https://hub.example/save/{ask_id}"}, {"label": "Skip"}]


def test_url_option_renders_a_style_5_link_button_with_the_ask_id(ask, tmp_path):
    a = ask.post(spec(options=URL_OPTIONS, recommendation=1))
    btns = [b for row in ask.calls[0][2]["components"] for b in row["components"]]
    assert btns[0] == {"type": 2, "style": 5, "label": "Add password",
                       "url": f"https://hub.example/save/{a['id']}"}
    assert btns[1]["custom_id"] == f"kask2:{a['id']}:1" and btns[1]["style"] == 1
    assert btns[1]["label"] == "2. Skip"
    assert _stored(ask, a["id"])["options"][0]["url"] == f"https://hub.example/save/{a['id']}"
    puts = [c for c in ask.calls if c[0] == "PUT"]
    assert len(puts) == 1                      # the link option gets no reaction


@pytest.mark.parametrize("url", ["http://hub.example/x", "javascript:alert(1)", "hub.example", "https://a b", ""])
def test_url_option_without_https_is_rejected(ask, url):
    with pytest.raises(ask.SpecError, match="https"):
        ask.validate(spec(options=[{"label": "Go", "url": url}, {"label": "No"}]))


def test_url_option_takes_no_action(ask):
    with pytest.raises(ask.SpecError, match="takes no action"):
        ask.validate(spec(options=[{"label": "Go", "url": "https://hub.example/x",
                                    "action": ["bin/example-card-hook.py"]}, {"label": "No"}]))


def test_url_option_is_never_an_answer(ask, tmp_path):
    a = ask.post(spec(options=URL_OPTIONS, recommendation=1))
    assert ask.cmd_answer(a["id"], 0, "1001") == "ignored"
    assert ask.load(a["id"])["status"] == "pending"
    assert ask.cmd_answer(a["id"], 1, "1001") == "answered"


def test_option_emojis_used_for_field_names_and_validated(ask):
    a = ask.post(spec(recommendation=None, no_recommendation="x",
                      options=[{"label": "Approve", "emoji": "✅"}, {"label": "Deny", "emoji": "🚫"}]))
    assert [f["name"] for f in a["embed"]["fields"]][:2] == ["✅ Approve", "🚫 Deny"]
    assert ask._emoji(a, 0) == "✅" and ask._emoji(a, 1) == "🚫"
    assert ask._emoji({"options": [{"label": "x"}]}, 0) == ask.NUMBER_EMOJI[0]
    reactions = [c[1] for c in ask.calls if c[0] == "PUT"]
    assert reactions[0].endswith(f"{urllib.parse.quote('✅')}/@me")
    assert reactions[1].endswith(f"{urllib.parse.quote('🚫')}/@me")
    with pytest.raises(ask.SpecError, match="emoji"):
        ask.validate(spec(options=[{"label": "A", "emoji": "🔥"}, {"label": "B"}]))
    with pytest.raises(ask.SpecError, match="emoji"):
        ask.validate(spec(options=[{"label": "A", "emoji": "✅"}, {"label": "B", "emoji": "✅"}]))


def test_cli_post_refuses_ask_with_no_answer_route(ask, tmp_path, monkeypatch, capsys):
    for k in ("KARAKOS_AGENT", "KARAKOS_SHARD"):
        monkeypatch.delenv(k, raising=False)
    bare = {k: v for k, v in spec().items() if k != "on_answer"}
    with pytest.raises(ask.SpecError, match="answer route"):
        ask.require_answer_route(bare)
    ask.require_answer_route({**bare, "poll_only": True})
    ask.require_answer_route({**bare, "on_answer": {"type": "buzz", "shard": "main"}})
    acts = [{"label": o["label"], "action": ["bin/example-card-hook.py"]} for o in spec()["options"]]
    ask.require_answer_route({**bare, "options": acts})
    f = tmp_path / "s.json"
    f.write_text(json.dumps(bare))
    assert ask.main(["post", "--spec", str(f)]) == 2
    assert "answer route" in capsys.readouterr().err and ask.calls == []
    monkeypatch.setenv("KARAKOS_AGENT", "main")          # the default route satisfies the gate
    ask.require_answer_route(bare)
    assert ask.main(["post", "--spec", str(f)]) == 0


def test_poll_only_ask_is_stored_without_on_answer(ask, monkeypatch):
    monkeypatch.delenv("KARAKOS_AGENT", raising=False)
    monkeypatch.delenv("KARAKOS_SHARD", raising=False)
    bare = {k: v for k, v in spec().items() if k != "on_answer"}
    a = ask.post({**bare, "poll_only": True})
    assert a["poll_only"] is True and a["on_answer"] is None
    ask.validate(bare)                       # a missing route is the CLI gate's job, not validate's


def test_poll_only_ask_gets_no_default_route_inside_an_agent(ask, monkeypatch):
    monkeypatch.setenv("KARAKOS_AGENT", "main")       # an agent's default route must not wake it
    bare = {k: v for k, v in spec().items() if k != "on_answer"}
    assert ask.post({**bare, "poll_only": True})["on_answer"] is None


def test_placeholder_args_pass_validation_and_are_stored(ask, tmp_path):
    _merge_asks_config(tmp_path, allowed_commands=["bin/example-card-hook.py"])
    s = spec(options=[{"label": "Approve it", "action": ["bin/example-card-hook.py", "approve", "{label}-{index}"]},
                      {"label": "Deny"}])
    ask.validate(s)
    a = ask.post(s)
    assert a["options"][0]["action"] == {"type": "command",
                                         "argv": ["bin/example-card-hook.py", "approve", "{label}-{index}"]}


def test_post_api_accepts_a_route_less_ask(ask, monkeypatch):
    for k in ("KARAKOS_AGENT", "KARAKOS_SHARD"):
        monkeypatch.delenv(k, raising=False)
    bare = {k: v for k, v in spec().items() if k != "on_answer"}
    a = ask.post(bare)                       # the CLI gate refuses this spec; the post() API does not
    assert a["on_answer"] is None and a["status"] == "pending" and ask.calls
    with pytest.raises(ask.SpecError, match="on_answer"):
        ask.validate({**bare, "on_answer": "poke"})      # a malformed route is still refused


def test_post_api_does_not_run_the_cli_gate(ask, monkeypatch):
    def gate_ran(spec):
        raise AssertionError("the answer-route gate ran for post()")
    monkeypatch.setattr(ask, "require_answer_route", gate_ran)
    ask.post(spec())


# ---- kinds, passthrough keys, mentions, UI mode (ported from the household asks) -----

CARD_KIND = {"card": {"min_options": 1}}
PRINCIPALS_HOOK = ("PRINCIPALS = {'mike': '1001', 'alice': '1002', 'bob': '1003'}\n"
                   "def resolve_principal(name):\n"
                   "    return {'id': PRINCIPALS[name], 'display': name} if name in PRINCIPALS else None\n")


def test_card_kind_validates_and_is_stored(ask, tmp_path):
    _merge_asks_config(tmp_path, kinds=CARD_KIND)
    one = spec(kind="card", options=[{"label": "Good call"}], recommendation=0)
    ask.validate(one)
    a = ask.post(one)
    assert a["kind"] == "card" and ask.load(a["id"])["kind"] == "card"


@pytest.mark.parametrize("kind", ["note", "Card", "", 1, ["card"], True])
def test_any_other_kind_is_rejected(ask, tmp_path, kind):
    _merge_asks_config(tmp_path, kinds=CARD_KIND)
    with pytest.raises(ask.SpecError, match="kind"):
        ask.validate(spec(kind=kind))
    with pytest.raises(ask.SpecError):
        ask.post(spec(kind=kind))
    assert ask.calls == []


def test_an_ask_without_kind_has_no_kind_key(ask):
    assert "kind" not in ask.post(spec())


def test_config_kind_min_options_replaces_the_lower_bound(ask, tmp_path):
    _merge_asks_config(tmp_path, kinds=CARD_KIND)
    ask.validate(spec(kind="card", options=[{"label": "x"}], recommendation=0))
    with pytest.raises(ask.SpecError, match="options"):
        ask.validate(spec(options=[{"label": "x"}], recommendation=0))   # no kind: still 2 minimum


def test_post_without_mention_has_empty_content(ask):
    ask.post(spec())
    payload = ask.calls[0][2]
    assert payload["content"] == "" and payload["allowed_mentions"] == {"users": []}


def test_unknown_mention_is_refused_before_any_post(ask):
    with pytest.raises(ask.SpecError, match="unknown principal: nobody"):
        ask.post(spec(mention=["nobody"]))
    assert ask.calls == []


def test_mention_resolves_through_the_hook(ask, tmp_path):
    set_hooks(tmp_path, PRINCIPALS_HOOK)
    ask.post(spec(mention=["alice", "bob"]))
    payload = ask.calls[0][2]
    assert payload["content"] == "<@1002> <@1003>"
    assert payload["allowed_mentions"] == {"users": ["1002", "1003"]}


def test_mention_owner_and_a_mention_of_the_same_id_ping_once(ask, tmp_path):
    set_hooks(tmp_path, PRINCIPALS_HOOK)
    ask.post(spec(mention_owner=True, mention=["mike", "alice"]))
    payload = ask.calls[0][2]
    assert payload["content"] == "<@1001> <@1002>"
    assert payload["allowed_mentions"] == {"users": ["1001", "1002"]}


def test_mention_owner_uses_the_owner_ids_hook(ask, tmp_path):
    set_hooks(tmp_path, "def owner_ids():\n    return ['1004', '1005']\n")
    ask.post(spec(mention_owner=True))
    assert ask.calls[0][2]["allowed_mentions"] == {"users": ["1004", "1005"]}


def test_buttons_ask_posts_rows_of_five_and_no_reactions(ask):
    opts = [{"label": "x" * 100}] + [{"label": f"opt{i}"} for i in range(1, 7)]
    a = ask.post(spec(options=opts, recommendation=0, ui="buttons"))
    rows = ask.calls[0][2]["components"]
    assert [len(r["components"]) for r in rows] == [5, 2] and all(r["type"] == 1 for r in rows)
    btns = [b for r in rows for b in r["components"]]
    assert [b["style"] for b in btns] == [1] + [2] * 6          # recommendation 0 is primary
    assert btns[0]["label"] == ("1. " + "x" * 100)[:80] and btns[1]["label"] == "2. opt1"
    assert [c[0] for c in ask.calls].count("PUT") == 0
    assert a["ui"] == "buttons" and a["embed"]["footer"]["text"] == f"Press a button to answer · ask {a['id']}"


def test_buttons_ask_seeds_no_reactions_and_poll_reads_none(ask):
    a = ask.post(spec(ui="buttons"))
    assert a["ui"] == "buttons" and ask.calls[0][2]["components"]
    assert [c[0] for c in ask.calls].count("PUT") == 0
    ask.calls.clear()
    ask.poll()
    assert not any("/reactions/" in c[1] for c in ask.calls)


def test_ui_for_hook_picks_the_mode(ask, tmp_path):
    set_hooks(tmp_path, "def ui_for(raw):\n    return 'reactions' if raw.get('title') == 'Protected' else None\n")
    a = ask.post(spec(title="Protected"))
    payload = ask.calls[0][2]
    assert a["ui"] == "reactions" and not payload["components"]
    assert [c[0] for c in ask.calls].count("PUT") == 2
    assert ask.post(spec())["ui"] == "both"


def test_bad_spec_ui_is_refused(ask):
    with pytest.raises(ask.SpecError, match="ui must be"):
        ask.validate(spec(ui="sometimes"))


def test_passthrough_keys_are_copied_and_nothing_else(ask, tmp_path):
    _merge_asks_config(tmp_path, passthrough_keys=["extra", "status"])
    a = ask.post(spec(extra={"n": 1}, blocked_waiter="amos", status="answered"))
    assert a["extra"] == {"n": 1} and ask.load(a["id"])["extra"] == {"n": 1}
    assert "blocked_waiter" not in a and a["status"] == "pending"


def test_validate_spec_hook_sees_the_raw_spec_and_the_ask(ask, tmp_path):
    set_hooks(tmp_path, "def validate_spec(raw, clean):\n    clean['checked_by'] = raw['title']\n")
    assert ask.post(spec())["checked_by"] == "T"


def test_decorate_embed_hook_recolours_the_open_embed(ask, tmp_path):
    set_hooks(tmp_path, "def decorate_embed(ask, embed):\n    embed['color'] = 0xFEE75C\n    return embed\n")
    a = ask.post(spec())
    assert ask.calls[0][2]["embeds"][0]["color"] == 0xFEE75C and a["embed"]["color"] == 0xFEE75C


def test_on_posting_runs_before_the_post_and_may_raise(ask, tmp_path):
    set_hooks(tmp_path, "def on_posting(ask):\n"
                        "    if ask['title'] == 'Stop':\n"
                        "        raise RuntimeError('not posted')\n"
                        "    ask['stamp'] = ask['id']\n")
    with pytest.raises(RuntimeError):
        ask.post(spec(title="Stop"))
    assert ask.calls == []
    a = ask.post(spec())
    assert a["stamp"] == a["id"] and ask.load(a["id"])["stamp"] == a["id"]


# ---- actions: option and on_answer commands, run-time allowlist, text answers ----------------

ALLOW_CARD_HOOK = {"allowed_commands": ["bin/example-card-hook.py"]}


def _command_calls(ask, monkeypatch, rc=0):
    """Record every subprocess.run call; each returns rc with empty output."""
    ran = []

    def fake(argv, **kw):
        ran.append({"argv": list(argv), "kw": kw})
        return ask.subprocess.CompletedProcess(argv, rc, "", "")
    monkeypatch.setattr(ask.subprocess, "run", fake)
    return ran


def test_run_time_allowlist_recheck(ask, tmp_path, monkeypatch):
    ran = _command_calls(ask, monkeypatch)
    a = {"id": "ask-1", "title": "t", "options": [{"label": "A", "action": None}],
         "on_answer": {"type": "command", "argv": ["/bin/echo", "hi"]}}
    res = ask.run_action(a, 0, "x")
    assert "not allowlisted" in res["error"] and res["exit"] is None
    assert ran == []


def test_placeholder_substitution_and_option_override(ask, tmp_path, monkeypatch):
    _merge_asks_config(tmp_path, **ALLOW_CARD_HOOK)
    aid = post(ask, tmp_path, options=[
        {"label": "Approve it", "action": ["bin/example-card-hook.py", "approve", "{label}-{index}"]},
        {"label": "Deny"}], recommendation=0)
    ran = _command_calls(ask, monkeypatch, rc=3)
    assert ask.cmd_answer(aid, 0, "1001") == "answered"
    assert len(ran) == 1
    assert ran[0]["argv"] == [str(ask.ROOT / "bin" / "example-card-hook.py"), "approve", "Approve it-0"]
    assert "shell" not in ran[0]["kw"] and ran[0]["kw"]["cwd"] == str(ask.ROOT)
    assert ask.wakes == []                                   # the option's command replaces on_answer
    saved = ask.load(aid)
    assert saved["action_result"]["exit"] == 3 and saved["wake"] == "sent"


def test_a_button_press_on_a_card_runs_the_answer_action_with_its_index(ask, tmp_path, monkeypatch):
    _merge_asks_config(tmp_path, kinds=CARD_KIND, **ALLOW_CARD_HOOK)
    options = [{"label": lab, "action": ["bin/example-card-hook.py", "answer", "hc-abc123", "--index", "{index}"]}
               for lab in ("Do it", "Later", "No")]
    aid = post(ask, tmp_path, kind="card", options=options, recommendation=None, no_recommendation="card")
    ran = _command_calls(ask, monkeypatch)
    assert ask.cmd_answer(aid, 2, "1001") == "answered"
    assert [c["argv"][1:] for c in ran] == [["answer", "hc-abc123", "--index", "2"]]
    assert ran[0]["argv"][0] == str(ask.ROOT / "bin" / "example-card-hook.py")


def test_a_failed_command_is_not_rerun_by_poll(ask, tmp_path, monkeypatch):
    _merge_asks_config(tmp_path, **ALLOW_CARD_HOOK)
    aid = post(ask, tmp_path, options=[
        {"label": "Approve it", "action": ["bin/example-card-hook.py", "approve"]}, {"label": "Deny"}],
        recommendation=0)
    ran = _command_calls(ask, monkeypatch, rc=1)
    ask.cmd_answer(aid, 0, "1001")
    ask.cmd_poll()
    ask.cmd_poll()
    assert len(ran) == 1
    saved = ask.load(aid)
    assert saved["action_result"]["exit"] == 1 and saved["wake"] == "sent"


def test_an_answer_with_no_on_answer_and_no_action_stores_a_null_result(ask, tmp_path, monkeypatch):
    ran = _command_calls(ask, monkeypatch)
    bare = {k: v for k, v in spec().items() if k != "on_answer"}
    aid = ask.post({**bare, "poll_only": True})["id"]
    assert ask.cmd_answer(aid, 1, "1001") == "answered"
    assert ask.load(aid)["action_result"] == {"type": None, "exit": None}
    assert ask.load(aid)["wake"] == "sent" and ran == []


# ---- answer command: outcomes, exit codes, answer record -----------------------------------------

@pytest.fixture
def hooks(ask, monkeypatch):
    """Hook functions by name, in place of the install's hooks module. A name not set is absent."""
    fns = {}
    monkeypatch.setattr(ask.ask_config, "hook", lambda name, root=None: fns.get(name))
    return fns


def _signed(**over):
    return {"sig": "good", "device_id": "dev_0001", "nonce": "n-0001", **over}


def _accept_signed(ask, hooks):
    """A verify_answer hook: accepts a payload whose sig is "good", refuses any other."""
    def verify(via, a, index, by_id, signed, now):
        if signed.get("sig") != "good":
            raise ask.AnswerRefused("bad signature")
    hooks["verify_answer"] = verify


def test_button_answer_records_its_via_and_interaction(ask, tmp_path):
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 1, "1001", interaction_id="i9") == "answered"
    saved = ask.load(a["id"])
    assert saved["status"] == "answered" and ask.wakes == [a["id"]]
    assert saved["answer"] == {"index": 1, "label": "B", "by": "<@1001>", "by_id": "1001",
                               "via": "button", "interaction_id": "i9"}
    patch = [c for c in ask.calls if c[0] == "PATCH"][-1]
    assert patch[2]["components"] == []
    assert "B by <@1001>" in patch[2]["embeds"][0]["fields"][-1]["value"]


def test_reaction_answer_records_reaction_via(ask, tmp_path):
    a = ask.post(spec(ui="reactions"))
    ask.reactions = {0: [1001]}
    assert ask.poll()["pending"] == 0
    ans = ask.load(a["id"])["answer"]
    assert ans["via"] == "reaction" and ans["by_id"] == "1001" and "interaction_id" not in ans


def test_non_owner_is_ignored_logged_and_leaves_the_ask_pending(ask, tmp_path):
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "2002") == "ignored"
    assert ask.cmd_answer(a["id"], 0, "") == "ignored"
    assert ask.load(a["id"])["status"] == "pending" and ask.wakes == []
    assert "answer-refused" in (tmp_path / "logs" / "ask.jsonl").read_text()


def test_missing_ask_is_outcome_missing_and_exit_3(ask, tmp_path, capsys):
    assert ask.cmd_answer("ask-nothere", 0, "1001") == "missing"
    assert ask.cmd_answer("../outside", 0, "1001") == "missing"
    assert ask.main(["answer", "ask-nothere", "--index", "0", "--by", "1001"]) == 3
    assert capsys.readouterr().out == "missing\n"


def test_outcome_word_and_exit_code_for_each_outcome(ask, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASK_EXTRA_OWNER_IDS", "1002")
    a = ask.post(spec())
    assert ask.main(["answer", a["id"], "0", "1001"]) == 0          # positional form
    assert capsys.readouterr().out == "answered\n"
    assert ask.main(["answer", a["id"], "1", "1002"]) == 1          # the first answer stands
    assert capsys.readouterr().out == "already\n"
    b = ask.post(spec())
    assert ask.main(["answer", b["id"], "0", "2002"]) == 1          # not an owner
    assert capsys.readouterr().out == "ignored\n"
    ask.close(b["id"], "resolved", "settled elsewhere")
    assert ask.main(["answer", b["id"], "0", "1001"]) == 1          # closed
    assert capsys.readouterr().out == "closed\n"


def test_second_answer_is_already_and_keeps_the_first(ask, tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_EXTRA_OWNER_IDS", "1002")
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001") == "answered"
    assert ask.cmd_answer(a["id"], 1, "1002") == "already"
    assert ask.load(a["id"])["answer"]["by_id"] == "1001"


def test_closed_ask_outcome_is_closed(ask, tmp_path):
    a = ask.post(spec())
    ask.close(a["id"], "resolved", "settled elsewhere")
    assert ask.cmd_answer(a["id"], 0, "1001") == "closed"


def test_button_answer_index_rules(ask, tmp_path):
    a = ask.post(spec(ui="buttons"))
    assert ask.cmd_answer(a["id"], 9, "1001") == "ignored"
    assert ask.cmd_answer(a["id"], -1, "1001") == "ignored"
    assert ask.cmd_answer(a["id"], None, "1001") == "ignored"       # a button answer needs an index
    assert ask.cmd_answer(a["id"], 0, "1001", via="reaction") == "ignored"   # no reactions on this ask
    assert ask.load(a["id"])["status"] == "pending"
    r = ask.post(spec(ui="reactions"))
    assert ask.cmd_answer(r["id"], 0, "1001") == "ignored"          # a reaction ask takes no button press
    assert ask.load(r["id"])["status"] == "pending"


def test_url_option_is_never_answered_by_reaction(ask, tmp_path):
    a = ask.post(spec(options=URL_OPTIONS, recommendation=1))
    assert ask.cmd_answer(a["id"], 0, "1001", via="reaction") == "ignored"
    assert ask.load(a["id"])["status"] == "pending"
    assert ask.cmd_answer(a["id"], 1, "1001", via="reaction") == "answered"


def test_button_with_device_or_signed_is_refused(ask, tmp_path):
    a = ask.post(spec(ui="buttons"))
    assert ask.cmd_answer(a["id"], 0, "1001", device="dev_0001") == "ignored"
    assert ask.cmd_answer(a["id"], 0, "1001", signed={}) == "ignored"
    assert ask.load(a["id"])["status"] == "pending" and ask.wakes == []


@pytest.mark.parametrize("ui", ["reactions", "buttons", "both"])
def test_signed_answer_recorded_on_any_ui(ask, tmp_path, hooks, ui):
    _accept_signed(ask, hooks)
    a = ask.post(spec(ui=ui))
    s = _signed()
    assert ask.cmd_answer(a["id"], 1, "1001", via="app-signed", device="dev_0001", signed=s,
                          now=1793500000) == "answered"
    ans = ask.load(a["id"])["answer"]
    assert ans["via"] == "app-signed" and ans["device_id"] == "dev_0001" and ans["signed"] == s
    assert ans["by_id"] == "1001" and ans["label"] == "B" and ask.wakes == [a["id"]]


def test_refused_signed_answers_leave_the_ask_pending(ask, tmp_path, hooks, capsys):
    _accept_signed(ask, hooks)
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(sig="forged")) == "ignored"
    assert "ask: signed answer refused: bad signature" in capsys.readouterr().err
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(device_id="dev_0002")) == "ignored"
    assert "device does not match" in capsys.readouterr().err
    assert ask.load(a["id"])["status"] == "pending" and ask.wakes == []


def test_signed_answer_without_signed_or_device_is_refused(ask, tmp_path, hooks):
    _accept_signed(ask, hooks)
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001") == "ignored"
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", signed=_signed()) == "ignored"
    assert ask.load(a["id"])["status"] == "pending"


def test_signed_via_with_no_hooks_module_is_refused(ask, tmp_path, capsys):
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed()) == "ignored"
    assert "ask: signed answer refused: no verify_answer hook" in capsys.readouterr().err
    assert ask.load(a["id"])["status"] == "pending"


def test_failing_verify_hook_fails_closed(ask, tmp_path, hooks, capsys):
    def boom(*args):
        raise RuntimeError("detail that stays in the log")
    hooks["verify_answer"] = boom
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed()) == "ignored"
    assert "verify_answer raised RuntimeError" in capsys.readouterr().err
    assert ask.load(a["id"])["status"] == "pending"


def test_signed_answer_from_the_cli_reads_its_payload_file(ask, tmp_path, hooks, capsys):
    _accept_signed(ask, hooks)
    a = ask.post(spec())
    f = tmp_path / "signed.json"
    f.write_text(json.dumps(_signed()))
    assert ask.main(["answer", a["id"], "1", "--by", "1001", "--via", "app-signed",
                     "--device", "dev_0001", "--signed-file", str(f), "--interaction-id", "i7"]) == 0
    assert capsys.readouterr().out == "answered\n"
    assert ask.load(a["id"])["answer"]["interaction_id"] == "i7"


def test_cli_index_and_user_flags_or_positionals_but_not_conflicting(ask, tmp_path):
    a = ask.post(spec())
    assert ask.main(["answer", a["id"], "0", "--by", "1001"]) == 0      # positional index, flag user
    assert ask.load(a["id"])["answer"]["index"] == 0
    b = ask.post(spec())
    assert ask.main(["answer", b["id"], "0", "--index", "1", "--by", "1001"]) == 1   # 0 and 1 disagree
    assert ask.load(b["id"])["status"] == "pending"
    c = ask.post(spec())
    assert ask.main(["answer", c["id"], "1", "1001"]) == 0               # both positional
    assert ask.load(c["id"])["answer"]["index"] == 1
    d = ask.post(spec())
    assert ask.main(["answer", d["id"], "--index", "0", "--by", "1001"]) == 0   # both flags
    assert ask.load(d["id"])["answer"]["index"] == 0


def test_unsigned_text_and_dismiss_answers_are_refused(ask, tmp_path, capsys):
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], None, "1001", kind="text") == "ignored"
    assert ask.cmd_answer(a["id"], None, "1001", kind="dismiss") == "ignored"
    assert ask.main(["answer", a["id"], "--kind", "dismiss", "--by", "1001"]) == 1
    assert ask.load(a["id"])["status"] == "pending"


def test_owner_ids_hook_replaces_the_env_owners(ask, tmp_path, hooks):
    hooks["owner_ids"] = lambda: ["1002"]
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001") == "ignored"
    assert ask.cmd_answer(a["id"], 0, "1002") == "answered"


def test_display_name_hook_credits_the_answer(ask, tmp_path, hooks):
    hooks["display_name"] = lambda uid: {"1001": "alice"}.get(uid)
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001") == "answered"
    ans = ask.load(a["id"])["answer"]
    assert ans["by"] == "alice" and ans["by_id"] == "1001"
    patch = [c for c in ask.calls if c[0] == "PATCH"][-1]
    assert "A by alice" in patch[2]["embeds"][0]["fields"][-1]["value"]


def test_refusal_from_a_hooks_own_class_keeps_its_reason(ask, tmp_path, hooks, capsys):
    class AnswerRefused(Exception):     # a hooks file's own copy of the class, not ask.AnswerRefused
        pass

    def verify(*args):
        raise AnswerRefused("bad signature")
    hooks["verify_answer"] = verify
    a = ask.post(spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed()) == "ignored"
    assert "ask: signed answer refused: bad signature" in capsys.readouterr().err
    assert ask.load(a["id"])["status"] == "pending"


# ---- text answers, dismissals, per-person asks (Build 11) -----------------------------------

HOOK_SCRIPT = "bin/example-card-hook.py"
ACTION_OPTIONS = [{"label": lab, "action": {"type": "command", "argv": [HOOK_SCRIPT, "answer", "--index", "{index}"]}}
                  for lab in ("Yes", "No")]


def action_spec(**over):
    """Two options that each run a command, and a poke on_answer: a text answer must use neither action."""
    return spec(options=[dict(o) for o in ACTION_OPTIONS], **over)


@pytest.fixture
def live(ask, tmp_path, hooks, monkeypatch):
    """The text and dismiss path with its effects recorded: wakes, subprocess runs, the owner list
    and display names. Nothing runs."""
    _merge_asks_config(tmp_path, allowed_commands=[HOOK_SCRIPT])
    _accept_signed(ask, hooks)
    hooks["owner_ids"] = lambda: ["1001", "1002"]
    hooks["display_name"] = lambda uid: {"1001": "alice", "1002": "bob"}.get(uid)
    woke, ran = [], []

    def fake_wake(a, route=None, text=None):
        woke.append({"id": a["id"], "route": route, "text": text})
        return True

    def fake_run(argv, **kw):
        entry = {"argv": list(argv), "text": None}
        if "--text-file" in argv:
            entry["text"] = Path(argv[argv.index("--text-file") + 1]).read_text()
        ran.append(entry)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(ask, "wake", fake_wake)
    monkeypatch.setattr(ask.subprocess, "run", fake_run)
    return SimpleNamespace(woke=woke, ran=ran)


def _patches(ask):
    return [c for c in ask.calls if c[0] == "PATCH"]


def test_text_answer_records_and_runs_only_on_answer(ask, tmp_path, live):
    a = ask.post(action_spec())
    words = "Neither. Book the 9am instead.\nThanks!"
    s = _signed(kind="text", text=words)
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001", signed=s,
                          now=1793500000, kind="text") == "answered"
    saved = ask.load(a["id"])
    assert saved["status"] == "answered" and saved["answered_at"] == 1793500000
    assert saved["answer"] == {"index": None, "label": None, "text": words, "kind": "text",
                               "by": "alice", "by_id": "1001", "via": "app-signed", "device": "dev_0001",
                               "device_id": "dev_0001", "signed": s}
    assert live.ran == []                                        # no option action
    assert live.woke == [{"id": a["id"], "route": {"type": "poke", "agent": "main"}, "text": words}]
    (patch,) = _patches(ask)
    assert patch[2]["embeds"][0]["fields"][-1] == {"name": "Answered", "value": f"Answered in the app: {words}"}
    assert patch[2]["components"] == []


def test_text_embed_shows_only_first_200_characters(ask, tmp_path, live):
    a = ask.post(action_spec())
    words = "a" * 150 + "b" * 100
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text=words), now=1793500000, kind="text") == "answered"
    value = _patches(ask)[0][2]["embeds"][0]["fields"][-1]["value"]
    assert value == "Answered in the app: " + "a" * 150 + "b" * 50
    assert ask.load(a["id"])["answer"]["text"] == words          # the record keeps all of it


def test_text_answer_with_no_on_answer_runs_nothing(ask, tmp_path, live):
    s = action_spec()
    del s["on_answer"]
    a = ask.post(s)
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text="hello"), now=1793500000, kind="text") == "answered"
    assert live.ran == [] and live.woke == []
    assert ask.load(a["id"])["action_result"] == {"type": None, "exit": None}


def test_text_answer_must_have_words_and_match_a_text_file(ask, tmp_path, live):
    a = ask.post(action_spec())
    signed = _signed(kind="text", text="signed words")
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001", signed=signed,
                          now=1793500000, kind="text", text="other words") == "ignored"
    assert ask.load(a["id"])["status"] == "pending"
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text="  "), now=1793500000, kind="text") == "ignored"
    assert ask.load(a["id"])["status"] == "pending"
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001", signed=signed,
                          now=1793500000, kind="text", text="signed words") == "answered"


def test_a_dismiss_payload_cannot_answer_as_text(ask, tmp_path, live):
    a = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="dismiss"), now=1793500000, kind="text") == "ignored"
    assert ask.load(a["id"])["status"] == "pending" and live.woke == []


def test_dismiss_closes_the_ask_and_runs_nothing(ask, tmp_path, live):
    a = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="dismiss"), now=1793500000, kind="dismiss") == "answered"
    saved = ask.load(a["id"])
    assert saved["status"] == "dismissed" and saved["dismissed_at"] == 1793500000
    assert saved["note"] == "dismissed from the app by alice"
    assert "answer" not in saved and saved["action_result"] is None
    assert saved["dismissal"]["by_id"] == "1001" and saved["dismissal"]["via"] == "app-signed"
    assert live.ran == [] and live.woke == []
    (patch,) = _patches(ask)
    assert patch[2]["embeds"][0]["fields"][-1] == {"name": "Dismissed", "value": "Dismissed in the app"}
    assert patch[2]["components"] == []


def test_dismissed_and_text_answered_asks_leave_the_pending_list(ask, tmp_path, live, capsys):
    a = ask.post(action_spec())
    b = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="dismiss"), kind="dismiss") == "answered"
    assert ask.cmd_answer(b["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text="x"), kind="text") == "answered"
    assert [k for k in ask.all_asks() if k["status"] == "pending"] == []
    capsys.readouterr()
    assert ask.main(["list"]) == 0
    assert capsys.readouterr().out == ""
    assert ask.poll()["answered"] == 0


@pytest.mark.parametrize("kind", ["text", "dismiss"])
def test_text_and_dismiss_refuse_a_real_option_index(ask, tmp_path, live, kind):
    a = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind=kind, text="x"), kind=kind) == "ignored"
    assert ask.load(a["id"])["status"] == "pending" and live.ran == [] and live.woke == []


def test_text_answer_cannot_close_a_closed_ask(ask, tmp_path, live):
    a = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="dismiss"), kind="dismiss") == "answered"
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text="late", nonce="n-0002"), kind="text") == "closed"
    assert ask.load(a["id"])["status"] == "dismissed" and live.ran == [] and live.woke == []


@pytest.mark.parametrize("kind,status", [("text", "answered"), ("dismiss", "dismissed")])
def test_cli_takes_no_index_for_text_and_dismiss(ask, tmp_path, live, kind, status):
    a = ask.post(action_spec())
    f = tmp_path / "signed.json"
    f.write_text(json.dumps(_signed(v=2, kind=kind, text="in my own words")))
    words = tmp_path / "words.txt"
    words.write_text("in my own words")
    argv = ["answer", a["id"], "--by", "1001", "--via", "app-signed", "--device", "dev_0001",
            "--signed-file", str(f), "--kind", kind]
    if kind == "text":
        argv += ["--text-file", str(words)]
    assert ask.main(argv) == 0
    assert ask.load(a["id"])["status"] == status
    if kind == "text":
        assert ask.load(a["id"])["answer"]["text"] == "in my own words"


def test_cli_text_file_must_match_the_signed_text(ask, tmp_path, live):
    a = ask.post(action_spec())
    f = tmp_path / "signed.json"
    f.write_text(json.dumps(_signed(v=2, kind="text", text="in my own words")))
    words = tmp_path / "words.txt"
    base = ["answer", a["id"], "--by", "1001", "--via", "app-signed", "--device", "dev_0001",
            "--signed-file", str(f), "--kind", "text"]
    words.write_text("different words")
    assert ask.main(base + ["--text-file", str(words)]) == 1
    assert ask.load(a["id"])["status"] == "pending" and live.woke == []
    words.write_text("in my own words")
    assert ask.main(base + ["--text-file", str(words)]) == 0
    assert ask.load(a["id"])["status"] == "answered"


def test_prepare_spec_can_change_channel_and_add_a_key(ask, tmp_path, hooks):
    (tmp_path / "config" / "channels.json").write_text(
        json.dumps({"channels": {"main": {"id": "555"}, "other": {"id": "777"}}}))
    hooks["prepare_spec"] = lambda s: {**s, "channel": "other", "footer": "from the hook"}
    a = ask.post(spec())
    assert a["channel_id"] == "777" and a["footer"] == "from the hook"
    assert ask.calls[0][1] == "/channels/777/messages"


def test_may_answer_refuses_a_non_target_for_every_kind(ask, tmp_path, hooks, live, capsys):
    hooks["may_answer"] = lambda a, uid: uid != "1001"
    a = ask.post(action_spec())
    assert ask.cmd_answer(a["id"], 0, "1001", via="button") == "ignored"
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="text", text="x"), kind="text") == "ignored"
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind="dismiss"), kind="dismiss") == "ignored"
    saved = ask.load(a["id"])
    assert saved["status"] == "pending" and saved.get("answer") is None
    assert ask.LOG.read_text().count('"reason": "not a target"') == 3
    assert ask.cmd_answer(a["id"], 1, "1002", via="button") == "answered"


@pytest.mark.parametrize("kind", ["text", "dismiss"])
def test_text_and_dismiss_need_a_verify_answer_hook_that_accepts(ask, tmp_path, live, hooks, kind):
    a = ask.post(action_spec())
    signed = _signed(kind=kind, text="x")
    hooks.pop("verify_answer")                                  # no hook: refused
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=signed, kind=kind) == "ignored"
    _accept_signed(ask, hooks)
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed(kind=kind, text="x", sig="bad"), kind=kind) == "ignored"
    assert ask.load(a["id"])["status"] == "pending" and live.ran == [] and live.woke == []
    assert ask.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=signed, kind=kind) == "answered"


# ---- id_hex_len and minting ------------------------------------------------------

def test_id_hex_len_6_mints_six_hex_digits(ask, tmp_path):
    _merge_asks_config(tmp_path, id_hex_len=6)
    a = ask.post(spec())
    assert re.match(r"^ask-[0-9a-f]{6}$", a["id"])


def test_default_id_is_ten_hex_digits(ask):
    a = ask.post(spec())
    assert re.match(r"^ask-[0-9a-f]{10}$", a["id"])


@pytest.mark.parametrize("bad", [5, 33, "6", 10.0, True, None])
def test_bad_id_hex_len_is_refused_and_posts_nothing(ask, tmp_path, bad):
    _merge_asks_config(tmp_path, id_hex_len=bad)
    with pytest.raises(ask.AskError, match="id_hex_len must be an int from 6 to 32"):
        ask.post(spec())
    assert ask.calls == [] and ask.all_asks() == []


def test_id_hex_len_bounds_are_accepted(ask, tmp_path):
    for n in (6, 32):
        _merge_asks_config(tmp_path, id_hex_len=n)
        assert len(ask.post(spec())["id"]) == len("ask-") + n


def test_minted_clash_mints_again(ask, monkeypatch):
    taken = "ask-" + "a" * 10
    ask.ask_dir().mkdir(parents=True, exist_ok=True)
    ask._path(taken).write_text("{}")
    minted = [SimpleNamespace(hex="a" * 32), SimpleNamespace(hex="b" * 32)]
    monkeypatch.setattr(ask.uuid, "uuid4", lambda: minted.pop(0))
    assert ask.post(spec())["id"] == "ask-" + "b" * 10
    assert minted == []


def test_five_clashes_exit_with_could_not_mint(ask, tmp_path, monkeypatch, capsys):
    ask.ask_dir().mkdir(parents=True, exist_ok=True)
    ask._path("ask-" + "a" * 10).write_text("{}")
    calls = []

    def same():
        calls.append(1)
        return SimpleNamespace(hex="a" * 32)
    monkeypatch.setattr(ask.uuid, "uuid4", same)
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec()))
    assert ask.main(["post", "--spec", str(f)]) == 1
    assert len(calls) == ask.ID_MINT_TRIES == 5
    assert "ask: could not mint a unique id" in capsys.readouterr().err
    assert ask.calls == []
