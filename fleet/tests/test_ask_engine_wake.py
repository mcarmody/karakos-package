"""bin/ask.py: wake delivery (buzz and poke), the deliver hook, wake retries and the text-answer route.

The real wake() runs; bin/poke.sh, the hive buzz and the hooks module are stubbed. No network.
"""
import importlib.util
import json
import os
import subprocess
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(os.path.abspath(__file__)).parent.parent
POKE_RC = {"value": [0]}


@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("OWNER_DISCORD_ID", "1001")
    monkeypatch.delenv("ASK_EXTRA_OWNER_IDS", raising=False)
    monkeypatch.delenv("KARAKOS_AGENT", raising=False)
    monkeypatch.delenv("KARAKOS_SHARD", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channels.json").write_text(
        json.dumps({"channels": {"main": {"id": "555"}}}))
    spec = importlib.util.spec_from_file_location("ask_wake_mod", ROOT / "bin" / "ask.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.posts = []
    m.reactions = {}
    m.subproc = []
    m.buzz = {"fail": True, "calls": []}

    def fake_discord(method, path, body=None):
        if method == "POST":
            return 200, {"id": "900"}
        return 200, {}

    def fake_run(argv, **kw):
        m.subproc.append(list(argv))
        if str(argv[0]).endswith("poke.sh"):
            rc = POKE_RC["value"].pop(0) if len(POKE_RC["value"]) > 1 else POKE_RC["value"][0]
            return subprocess.CompletedProcess(argv, rc, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    class Resp:
        status = 202

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        m.buzz["calls"].append(json.loads(req.data.decode()))
        if m.buzz["fail"]:
            raise urllib.error.URLError("refused")
        return Resp()

    monkeypatch.setattr(m, "discord", fake_discord)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    monkeypatch.setattr(m.subprocess, "run", fake_run)
    monkeypatch.setattr(m.urllib.request, "urlopen", fake_urlopen)
    return m


def spec(**over):
    s = {"channel": "main", "title": "Pick one", "problem": "Which?",
         "options": [{"label": "Approve it", "rationale": "because"}, {"label": "Deny"}, {"label": "Later"}],
         "recommendation": 0, "on_answer": {"type": "poke", "agent": "builder"}}
    s.update(over)
    return s


def pending(ask, tmp_path, **over):
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(spec(**over)))
    aid = ask.cmd_post(str(f))
    ask_subproc_clear(ask)
    return aid


def ask_subproc_clear(ask):
    ask.subproc.clear()


def merge_config(tmp_path, **keys):
    cfg = tmp_path / "config" / "asks.json"
    merged = json.loads(cfg.read_text()) if cfg.exists() else {}
    cfg.write_text(json.dumps({**merged, **keys}))


def pokes(ask):
    return [a for a in ask.subproc if str(a[0]).endswith("poke.sh")]


def test_answer_text_and_poke_action(ask, tmp_path):
    aid = pending(ask, tmp_path)
    assert ask.cmd_answer(aid, 0, "1001") == "answered"
    assert pokes(ask) == [[str(ask.ROOT / "bin" / "poke.sh"), "--agent", "builder", "--source", "ask",
                           "--reply-channel", "main", f"ask {aid} answered: Approve it"]]
    saved = ask.load(aid)
    assert saved["action_result"] == {"type": "poke", "exit": 0, "out": "", "err": ""}
    assert saved["wake"] == "sent"


def test_buzz_is_tried_first_and_poke_only_when_refused(ask, tmp_path):
    aid = pending(ask, tmp_path, on_answer={"type": "buzz", "shard": "helper"})
    ask.buzz["fail"] = False
    assert ask.cmd_answer(aid, 0, "1001") == "answered"
    assert ask.buzz["calls"] == [{"from": "", "to": "helper", "message": f"ask {aid} answered: Approve it"}]
    assert pokes(ask) == []
    assert ask.load(aid)["action_result"] == {"type": "buzz", "exit": 0, "out": "", "err": ""}


def test_deliver_hook_result_is_stored_and_no_poke_runs(ask, tmp_path):
    hook = tmp_path / "hooks" / "ask_hooks.py"
    hook.parent.mkdir()
    hook.write_text("def deliver(ask, route, index, text):\n"
                    "    return {'type': 'poke', 'exit': 0, 'out': 'delivered by hook', 'err': ''}\n")
    merge_config(tmp_path, hooks="hooks/ask_hooks.py")
    aid = pending(ask, tmp_path)
    assert ask.cmd_answer(aid, 0, "1001") == "answered"
    assert pokes(ask) == []
    saved = ask.load(aid)
    assert saved["action_result"] == {"type": "poke", "exit": 0, "out": "delivered by hook", "err": ""}
    assert saved["wake"] == "sent"


def test_deliver_hook_that_raises_is_a_failed_wake_and_poll_retries_it(ask, tmp_path):
    hook = tmp_path / "hooks" / "ask_hooks.py"
    hook.parent.mkdir()
    flag = tmp_path / "hook-fails"
    hook.write_text("import os\n"
                    "def deliver(ask, route, index, text):\n"
                    f"    if os.path.exists({str(flag)!r}):\n"
                    "        raise RuntimeError('boom')\n"
                    "    return None\n")
    merge_config(tmp_path, hooks="hooks/ask_hooks.py")
    flag.write_text("")
    aid = pending(ask, tmp_path)
    ask.cmd_answer(aid, 0, "1001")
    assert ask.load(aid)["wake"] == "wake_failed"
    assert ask.load(aid)["action_result"]["exit"] is None
    assert pokes(ask) == []
    flag.unlink()
    ask.subproc.clear()
    ask.cmd_poll()
    assert ask.load(aid)["wake"] == "sent"
    assert len(pokes(ask)) == 1                 # the default delivery ran once the hook returned None


def test_failed_poke_wake_is_retried_once_by_poll_then_sent(ask, tmp_path):
    aid = pending(ask, tmp_path)
    POKE_RC["value"] = [1, 0]
    try:
        ask.cmd_answer(aid, 0, "1001")
        assert ask.load(aid)["wake"] == "wake_failed"
        ask.subproc.clear()
        ask.cmd_poll()
        assert ask.load(aid)["wake"] == "sent"
        assert len(pokes(ask)) == 1
        ask.subproc.clear()
        ask.cmd_poll()                          # sent asks are never woken again
        assert pokes(ask) == []
    finally:
        POKE_RC["value"] = [0]


def test_failed_buzz_wake_falls_back_to_poke_and_poll_retries_the_buzz(ask, tmp_path):
    aid = pending(ask, tmp_path, on_answer={"type": "buzz", "shard": "helper"})
    POKE_RC["value"] = [1]
    try:
        ask.cmd_answer(aid, 0, "1001")
        saved = ask.load(aid)
        assert saved["wake"] == "wake_failed" and saved["action_result"]["type"] == "buzz"
        assert len(pokes(ask)) == 1             # the refused buzz fell back to poke, which failed
        ask.buzz["fail"] = False
        ask.subproc.clear()
        ask.cmd_poll()
        assert ask.load(aid)["wake"] == "sent"
        assert pokes(ask) == []
    finally:
        POKE_RC["value"] = [0]


def test_text_answer_never_runs_a_command_on_answer(ask, tmp_path):
    merge_config(tmp_path, allowed_commands=["bin/example-card-hook.py"],
                 text_answer_route={"type": "buzz", "shard": "helper"})
    ask.buzz["fail"] = False
    a = {"id": "ask-0000aa", "channel_id": "1", "options": [{"label": "Approve", "action": None}],
         "on_answer": {"type": "command", "argv": ["bin/example-card-hook.py", "{label}"]}}
    res = ask.run_action(a, None, "my words")
    assert res == {"type": "buzz", "exit": 0, "out": "", "err": ""}
    assert ask.buzz["calls"] == [{"from": "", "to": "helper", "message": "ask ask-0000aa answered: my words"}]
    assert ask.subproc == []                    # no command ran


def test_text_answer_route_is_used_for_a_text_answer_on_a_command_ask(ask, tmp_path):
    merge_config(tmp_path, allowed_commands=["bin/example-card-hook.py"],
                 text_answer_route={"type": "poke", "agent": "helper"})
    a = {"id": "ask-0000bb", "channel_id": "1", "channel_name": "main", "options": [{"label": "Approve", "action": None}],
         "on_answer": {"type": "command", "argv": ["bin/example-card-hook.py", "{label}"]}}
    res = ask.run_action(a, None, "in my words")
    assert res == {"type": "poke", "exit": 0, "out": "", "err": ""}
    assert pokes(ask) == [[str(ask.ROOT / "bin" / "poke.sh"), "--agent", "helper", "--source", "ask",
                           "--reply-channel", "main", "ask ask-0000bb answered: in my words"]]
    assert all(not str(c[0]).endswith("example-card-hook.py") for c in ask.subproc)


def test_text_answer_on_a_command_ask_with_no_text_route_stores_null_and_runs_nothing(ask, tmp_path):
    merge_config(tmp_path, allowed_commands=["bin/example-card-hook.py"])
    a = {"id": "ask-0000cc", "channel_id": "1", "options": [{"label": "Approve", "action": None}],
         "on_answer": {"type": "command", "argv": ["bin/example-card-hook.py", "{label}"]}}
    assert ask.run_action(a, None, "my words") == {"type": None, "exit": None}
    assert ask.subproc == []


def test_a_text_route_with_an_unknown_type_is_ignored(ask, tmp_path):
    merge_config(tmp_path, allowed_commands=["bin/example-card-hook.py"],
                 text_answer_route={"type": "command", "argv": ["bin/example-card-hook.py"]})
    a = {"id": "ask-0000dd", "channel_id": "1", "options": [{"label": "Approve", "action": None}],
         "on_answer": {"type": "command", "argv": ["bin/example-card-hook.py"]}}
    assert ask.run_action(a, None, "x") == {"type": None, "exit": None}
    assert ask.subproc == []


def test_a_wake_failed_before_action_results_existed_is_still_retried(ask, tmp_path):
    aid = pending(ask, tmp_path)
    rec = ask.load(aid)
    rec.update({"status": "answered", "wake": "wake_failed", "action_result": None,
                "answer": {"index": 0, "label": "Approve it", "by": "1001"}})
    ask.save(rec)
    ask.cmd_poll()
    assert ask.load(aid)["wake"] == "sent"
    assert len(pokes(ask)) == 1
