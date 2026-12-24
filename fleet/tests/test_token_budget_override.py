#!/usr/bin/env python3
"""lib/token_budget_override.py + bin/token-budget-override.py: the per-session 4h-budget override.

Run:  python3 -m pytest tests/test_token_budget_override.py
"""
import importlib.util
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import token_budget_override as tbo  # noqa: E402


@pytest.fixture(autouse=True)
def path(tmp_path, monkeypatch):
    p = tmp_path / "state" / "token-budget-override.json"
    monkeypatch.setattr(tbo, "PATH", p)
    return p


def test_default_path_is_under_the_gitignored_state_dir():
    spec = importlib.util.spec_from_file_location("tbo_fresh", ROOT / "lib" / "token_budget_override.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.PATH.parent.name == "state" and m.PATH.name == "token-budget-override.json"


def test_save_get_clear_round_trip():
    assert tbo.get("amos-crab") is None
    tbo.save("amos-crab", True, 80)
    got = tbo.get("amos-crab")
    assert got["enabled"] is True and got["millions"] == 80 and got["ts"]
    tbo.save("amos-crab", False)
    assert tbo.get("amos-crab") == {"enabled": False, "millions": None, "ts": tbo.load_all()["amos-crab"]["ts"]}
    assert tbo.clear("amos-crab") is True
    assert tbo.get("amos-crab") is None
    assert tbo.clear("amos-crab") is False


def test_off_drops_a_millions_value():
    tbo.save("a", False, 50)
    assert tbo.get("a")["millions"] is None


def test_write_is_atomic_and_leaves_no_tmp(path):
    tbo.save("a", True)
    assert json.loads(path.read_text())["a"]["enabled"] is True
    assert [p.name for p in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", '"x"', ""])
def test_corrupt_file_reads_as_no_override(path, body):
    path.parent.mkdir(parents=True)
    path.write_text(body)
    assert tbo.load_all() == {}
    assert tbo.get("a") is None
    assert tbo.effective("a", None) is None


def test_malformed_entries_are_ignored(path):
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"a": {"enabled": "yes"}, "b": 5, "c": {"enabled": True, "millions": "lots"},
                                "d": {"enabled": True, "millions": 99999}}))
    assert tbo.get("a") is None and tbo.get("b") is None
    assert tbo.get("c")["millions"] is None and tbo.get("d")["millions"] is None


@pytest.mark.parametrize("bad", [0, -1, 0.5, float("nan"), float("inf"), 1001, True, "5", None.__class__])
def test_millions_validation_rejects(bad):
    with pytest.raises(ValueError):
        tbo.save("a", True, bad)
    assert tbo.get("a") is None


@pytest.mark.parametrize("ok", [1, 1.5, 50, 1000])
def test_millions_validation_accepts(ok):
    assert tbo.save("a", True, ok)["millions"] == ok


def test_session_key_vs_shard_key_lookup():
    tbo.save("amos-crab", False)                       # the shard's primary
    tbo.save("amos-crab::111", True, 90)               # one worker
    assert tbo.effective("amos-crab", None)["enabled"] is False
    assert tbo.effective("amos-crab", "111")["millions"] == 90
    assert tbo.load_all().keys() == {"amos-crab", "amos-crab::111"}


def test_sibling_session_is_untouched():
    tbo.save("amos-crab::111", False)
    assert tbo.effective("amos-crab", "222") is None
    assert tbo.effective("amos-crab", "222", default_session=False) is None
    assert tbo.effective("amos-crab", None) is None
    assert tbo.effective("amos", "111") is None


def test_only_the_default_session_falls_back_to_the_shard_entry():
    tbo.save("amos-crab", False)
    assert tbo.effective("amos-crab", "111", default_session=True)["enabled"] is False
    assert tbo.effective("amos-crab", "111", default_session=False) is None
    tbo.save("amos-crab::111", True, 70)               # its own entry wins
    assert tbo.effective("amos-crab", "111", default_session=True)["millions"] == 70


def test_cli_set_show_clear(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("tbo_cli", ROOT / "bin" / "token-budget-override.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    assert cli.main(["set", "--agent", "amos-crab", "--session", "5", "--enabled", "on", "--millions", "80"]) == 0
    assert "amos-crab::5" in capsys.readouterr().out
    assert tbo.get("amos-crab::5")["millions"] == 80
    assert cli.main(["set", "--agent", "amos-crab", "--enabled", "off"]) == 0
    assert "LIFTED" in capsys.readouterr().out
    assert cli.main(["set", "--agent", "amos-crab", "--enabled", "on", "--millions", "0"]) == 2
    assert tbo.get("amos-crab")["enabled"] is False    # the bad write changed nothing
    assert cli.main(["show", "--agent", "amos-crab"]) == 0
    assert "override: hold LIFTED" in capsys.readouterr().out
    assert cli.main(["clear", "--agent", "amos-crab", "--session", "5"]) == 0
    assert tbo.get("amos-crab::5") is None


def test_cli_is_executable():
    assert (ROOT / "bin" / "token-budget-override.py").stat().st_mode & 0o111
