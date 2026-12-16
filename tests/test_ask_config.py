"""lib/ask_config.py: install settings, the state directory and the hooks loader; lib/paths.py."""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import ask_config  # noqa: E402
import paths  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.delenv("WORKSPACE_ROOT", raising=False)
    (tmp_path / "config").mkdir()
    return tmp_path


def write_config(home, body):
    (home / "config" / "asks.json").write_text(json.dumps(body))


def test_load_defaults_without_file(home):
    assert ask_config.load() == ask_config.DEFAULTS
    assert ask_config.load()["state_dir"] == "data/asks"


def test_load_bad_json_returns_defaults(home):
    (home / "config" / "asks.json").write_text("{not json")
    assert ask_config.load() == ask_config.DEFAULTS


def test_load_ignores_unknown_keys_and_keeps_defaults_for_the_rest(home):
    write_config(home, {"state_dir": "state/asks", "no_such_key": 1})
    cfg = ask_config.load()
    assert cfg["state_dir"] == "state/asks"
    assert "no_such_key" not in cfg
    assert cfg["default_ui"] == "both"


def test_ask_dir_default(home):
    assert ask_config.ask_dir() == home / "data" / "asks"


def test_ask_dir_with_state_dir_set(home):
    write_config(home, {"state_dir": "state/asks"})
    assert ask_config.ask_dir() == home / "state" / "asks"


@pytest.mark.parametrize("state_dir", ["../x", "/tmp/x"])
def test_ask_dir_rejects_paths_outside_the_root(home, state_dir):
    write_config(home, {"state_dir": state_dir})
    with pytest.raises(ValueError):
        ask_config.ask_dir()


def test_hook_loads_module_and_calls_owner_ids(home):
    (home / "hooks").mkdir()
    (home / "hooks" / "h.py").write_text("def owner_ids():\n    return ['1001']\n")
    write_config(home, {"hooks": "hooks/h.py"})
    assert ask_config.call("owner_ids", default=[]) == ["1001"]
    assert ask_config.hook("owner_ids") is not None
    assert ask_config.hook("no_such_hook") is None


def test_hook_refuses_a_path_outside_the_workspace(home, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "h.py"
    outside.write_text("def owner_ids():\n    return ['1001']\n")
    write_config(home, {"hooks": str(outside)})
    assert ask_config.hook("owner_ids") is None
    assert ask_config.call("owner_ids", default="none") == "none"


def test_hook_that_raises_on_import_logs_hooks_error_and_is_none(home):
    (home / "bad.py").write_text("raise RuntimeError('boom')\n")
    write_config(home, {"hooks": "bad.py"})
    assert ask_config.hook("owner_ids") is None
    events = [json.loads(line)["event"] for line in
              (home / "logs" / "ask.jsonl").read_text().splitlines()]
    assert events == ["hooks-error"]


def test_call_passes_arguments_and_propagates_hook_errors(home):
    (home / "h.py").write_text("def on_answer(ask):\n    raise ValueError('refused')\n")
    write_config(home, {"hooks": "h.py"})
    with pytest.raises(ValueError, match="refused"):
        ask_config.call("on_answer", {"id": "1001"})


def test_paths_home_follows_karakos_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    assert paths.home() == tmp_path
    assert paths.state() == tmp_path / "state"
    assert paths.workspace_path() == tmp_path


def test_paths_core_follows_karakos_core(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_CORE", str(tmp_path))
    assert paths.core() == tmp_path
    monkeypatch.delenv("KARAKOS_CORE")
    assert paths.core() == ROOT


def test_relay_edit_grant_reads_the_configured_state_dir(tmp_path, monkeypatch):
    pytest.importorskip("discord", reason="relay.py imports discord.py")
    ws = tmp_path / "ws"
    (ws / "config").mkdir(parents=True)
    (ws / "logs").mkdir()
    (ws / "config" / "asks.json").write_text(json.dumps({"state_dir": "state/asks"}))
    (ws / "state" / "asks").mkdir(parents=True)
    (ws / "state" / "asks" / "ask-x.json").write_text(json.dumps({
        "id": "ask-x", "kind": "edit-grant", "asked_by": "helper",
        "grant": {"agent": "helper", "paths": ["config/*"], "ttl_min": 10}}))
    monkeypatch.setenv("WORKSPACE_ROOT", str(ws))
    spec = importlib.util.spec_from_file_location("relay_state_dir_under_test", ROOT / "bin" / "relay.py")
    relay = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = relay
    spec.loader.exec_module(relay)
    monkeypatch.delenv("WORKSPACE_ROOT")
    shown = ("helper asks to edit protected paths: config/*. Reason: r. "
             "Valid for 10 min after approval.")
    relay._record_edit_grant("ask-x", "1001", shown)
    grants = (ws / ".karakos" / "edit-grants.jsonl").read_text().splitlines()
    assert len(grants) == 1 and json.loads(grants[0])["ask_id"] == "ask-x"
