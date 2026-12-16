"""bin/ask.py kind "card": the on_dismiss and on_text argv a kind configures in config/asks.json.
Discord, the wake route, the verify_answer hook and every subprocess are stubbed; nothing runs."""
import importlib.util
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPT = "bin/example-card-hook.py"
CARD_KIND = {"card": {
    "min_options": 1,
    "on_dismiss": [HOOK_SCRIPT, "dismissed", "--ask", "{ask_id}"],
    "on_text": [HOOK_SCRIPT, "note", "--ask", "{ask_id}", "--text-file", "{text_file}"],
}}


def card_spec(**over):
    s = {"channel": "main", "kind": "card", "title": "Add to the to-do list: buy milk",
         "problem": "DRY RUN: nothing will happen.", "recommendation": 0,
         "options": [{"label": "Good call", "action": {"type": "command",
                                                        "argv": [HOOK_SCRIPT, "answer", "--index", "{index}"]}}],
         "on_answer": {"type": "poke", "agent": "main"}}
    s.update(over)
    return s


PLAIN = {"channel": "main", "title": "Pick one", "problem": "Which?", "recommendation": 0,
         "options": [{"label": "A"}, {"label": "B"}], "on_answer": {"type": "poke", "agent": "main"}}


@pytest.fixture
def card(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("OWNER_DISCORD_ID", "1001")
    monkeypatch.delenv("ASK_EXTRA_OWNER_IDS", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channels.json").write_text(json.dumps({"channels": {"main": {"id": "555"}}}))
    (tmp_path / "config" / "asks.json").write_text(json.dumps({"kinds": CARD_KIND, "allowed_commands": [HOOK_SCRIPT]}))
    spec = importlib.util.spec_from_file_location("ask_kinds_mod", ROOT / "bin" / "ask.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    calls, woke, ran, fns = [], [], [], {}
    rc = {"code": 0}

    def fake_discord(method, path, body=None):
        calls.append((method, path, body))
        return (200, {"id": "900"}) if method == "POST" else (200, {})

    def fake_wake(a, route=None, text=None):
        woke.append({"id": a["id"], "route": route, "text": text})
        return True

    def fake_run(argv, **kw):
        entry = {"argv": list(argv), "text": None, "path": None}
        if "--text-file" in argv:
            entry["path"] = argv[argv.index("--text-file") + 1]
            entry["text"] = Path(entry["path"]).read_text()
        ran.append(entry)
        return subprocess.CompletedProcess(argv, rc["code"], "", "")

    def verify(via, a, index, by_id, signed, now):
        if signed.get("sig") != "good":
            raise m.AnswerRefused("bad signature")

    fns["verify_answer"] = verify
    monkeypatch.setattr(m, "discord", fake_discord)
    monkeypatch.setattr(m, "wake", fake_wake)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    monkeypatch.setattr(m.subprocess, "run", fake_run)
    monkeypatch.setattr(m.ask_config, "hook", lambda name, root=None: fns.get(name))
    return SimpleNamespace(m=m, calls=calls, woke=woke, ran=ran, rc=rc, tmp=tmp_path)


def _signed(kind, text=""):
    return {"sig": "good", "device_id": "dev_0001", "nonce": "n-0001", "kind": kind, "text": text}


def _dismiss(c, a):
    return c.m.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed("dismiss"), now=1793500000, kind="dismiss")


def _text(c, a, words):
    return c.m.cmd_answer(a["id"], None, "1001", via="app-signed", device="dev_0001",
                          signed=_signed("text", words), now=1793500000, kind="text")


def test_dismissing_a_card_runs_its_on_dismiss_argv(card):
    a = card.m.post(card_spec())
    assert _dismiss(card, a) == "answered"
    assert card.m.load(a["id"])["status"] == "dismissed"
    assert [e["argv"] for e in card.ran] == [[str(card.m.ROOT / HOOK_SCRIPT), "dismissed", "--ask", a["id"]]]
    assert card.woke == []                                       # no on_answer, no option action


def test_a_failing_dismiss_hook_does_not_undo_the_dismissal(card):
    card.rc["code"] = 1
    a = card.m.post(card_spec())
    assert _dismiss(card, a) == "answered"
    assert card.m.load(a["id"])["status"] == "dismissed" and len(card.ran) == 1
    assert "card-hook-failed" in card.m.LOG.read_text()


def test_dismissing_an_ask_without_kind_runs_nothing(card):
    a = card.m.post(dict(PLAIN))
    assert _dismiss(card, a) == "answered"
    assert card.ran == []


def test_a_text_answer_on_a_card_runs_on_text_not_on_answer_or_a_poke(card):
    a = card.m.post(card_spec())
    assert _text(card, a, "make it Thursday") == "answered"
    saved = card.m.load(a["id"])
    assert saved["status"] == "answered" and saved["answer"]["index"] is None and saved["answer"]["label"] is None
    assert len(card.ran) == 1
    argv = card.ran[0]["argv"]
    assert argv[:4] == [str(card.m.ROOT / HOOK_SCRIPT), "note", "--ask", a["id"]] and argv[4] == "--text-file"
    assert card.ran[0]["text"] == "make it Thursday"
    assert not Path(card.ran[0]["path"]).exists()                # the temp file is deleted after
    assert card.woke == []
    assert not any("answer" in e["argv"] for e in card.ran)


def test_a_text_answer_without_kind_still_goes_to_on_answer(card):
    a = card.m.post(dict(PLAIN))
    assert _text(card, a, "my words") == "answered"
    assert card.ran == []
    assert card.woke == [{"id": a["id"], "route": {"type": "poke", "agent": "main"}, "text": "my words"}]


def test_a_card_hook_outside_allowed_commands_runs_nothing(card):
    a = card.m.post(card_spec())                                 # posted while the hook is allowed
    (card.tmp / "config" / "asks.json").write_text(json.dumps({"kinds": CARD_KIND, "allowed_commands": []}))
    assert _dismiss(card, a) == "answered"                       # the run-time recheck refuses it
    saved = card.m.load(a["id"])
    assert saved["status"] == "dismissed" and card.ran == []
    assert saved["action_result"]["exit"] is None and "not allowlisted" in saved["action_result"]["error"]
