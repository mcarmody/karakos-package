"""Unit tests for bin/lib/relay_config.py — the SIGHUP/mtime hot-reload
helper the standalone relays (agent-chat-relay, telchar-relay) use for the
config they own: channel maps and allowlists.

The property under test is the swap rule: a reload parses into a NEW object
first and only then replaces `current`; any failure (missing file, bad JSON,
parse() raising) logs and leaves the previous config in place. Plus: SIGHUP
actually triggers a reload under asyncio, and the mtime poll reloads once
per change rather than once per tick.
"""

import asyncio
import importlib.util
import json
import os
import pathlib
import signal
import sys
import time

import pytest

REPO = pathlib.Path(os.path.abspath(__file__)).parent.parent

_spec = importlib.util.spec_from_file_location(
    "relay_config", REPO / "bin" / "lib" / "relay_config.py")
relay_config = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = relay_config
_spec.loader.exec_module(relay_config)

ReloadableConfig = relay_config.ReloadableConfig


def _parse_ids(data):
    if not isinstance(data, dict) or "ids" not in data:
        raise ValueError("need ids")
    return relay_config.int_set(data["ids"], "ids")


def _write(path, obj):
    path.write_text(json.dumps(obj))


@pytest.fixture
def logs():
    return []


@pytest.fixture
def cfg_path(tmp_path):
    return tmp_path / "relay.json"


# ---------------------------------------------------------------------------
# load()
# ---------------------------------------------------------------------------

def test_load_uses_file_when_present(cfg_path, logs):
    _write(cfg_path, {"ids": [1, 2]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    assert cfg.load() is True
    assert cfg.current == {1, 2}
    assert cfg.source == "file"


def test_load_falls_back_to_default_when_file_absent(cfg_path, logs):
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    assert cfg.load() is False
    assert cfg.current == {9}
    assert cfg.source == "default"
    assert any("built-in default" in line for line in logs)


def test_load_falls_back_to_default_when_file_rejected(cfg_path, logs):
    cfg_path.write_text("{not json")
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    assert cfg.load() is False
    assert cfg.current == {9}
    assert cfg.source == "default"
    assert cfg.last_error is not None
    assert any("REJECTED" in line for line in logs)


def test_load_without_default_raises_on_missing_file(cfg_path, logs):
    cfg = ReloadableConfig(cfg_path, _parse_ids, log=logs.append)
    with pytest.raises(FileNotFoundError):
        cfg.load()
    assert cfg.loaded is False


def test_current_before_load_raises(cfg_path):
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set())
    with pytest.raises(RuntimeError):
        cfg.current


# ---------------------------------------------------------------------------
# reload() — the swap rule
# ---------------------------------------------------------------------------

def test_reload_swaps_on_success(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    _write(cfg_path, {"ids": [1, 2, 3]})
    assert cfg.reload() is True
    assert cfg.current == {1, 2, 3}
    assert cfg.reloads_ok == 1 and cfg.reloads_rejected == 0


def test_reload_keeps_old_config_on_bad_json(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    before = cfg.current
    cfg_path.write_text('{"ids": [1, 2')   # half-saved file
    assert cfg.reload() is False
    assert cfg.current is before            # same object, not a copy
    assert cfg.current == {1}
    assert cfg.reloads_rejected == 1
    assert "REJECTED" in logs[-1] and "keeping" in logs[-1]


def test_reload_keeps_old_config_when_parse_raises(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    _write(cfg_path, {"ids": ["not-an-id"]})   # valid JSON, rejected by parse()
    assert cfg.reload() is False
    assert cfg.current == {1}
    assert "not an integer id" in cfg.last_error


def test_reload_keeps_old_config_when_file_deleted(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    cfg.load()
    cfg_path.unlink()
    assert cfg.reload() is False
    assert cfg.current == {1}          # NOT reverted to the default
    assert cfg.source == "file"


def test_reload_from_default_start_picks_up_new_file(cfg_path, logs):
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    cfg.load()
    assert cfg.source == "default"
    _write(cfg_path, {"ids": [4]})
    assert cfg.reload() is True
    assert cfg.current == {4}
    assert cfg.source == "file"


def test_rejected_reload_log_names_default_when_still_on_default(cfg_path, logs):
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    cfg.load()
    cfg_path.write_text("garbage")
    cfg.reload()
    assert "keeping built-in default" in logs[-1]


def test_on_change_runs_only_after_successful_swap(cfg_path, logs):
    seen = []
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append,
                           on_change=seen.append)
    cfg.load()
    assert seen == [{1}]
    cfg_path.write_text("garbage")
    cfg.reload()
    assert seen == [{1}]               # rejected reload: no callback
    _write(cfg_path, {"ids": [2]})
    cfg.reload()
    assert seen == [{1}, {2}]


def test_on_change_runs_with_default_at_startup(cfg_path, logs):
    seen = []
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={7}, log=logs.append,
                           on_change=seen.append)
    cfg.load()
    assert seen == [{7}]


# ---------------------------------------------------------------------------
# poll() — mtime-driven
# ---------------------------------------------------------------------------

def _bump_mtime(path):
    st = path.stat()
    os.utime(path, (st.st_atime + 5, st.st_mtime + 5))


def test_poll_noop_when_unchanged(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    assert cfg.poll() is False
    assert cfg.reloads_ok == 0


def test_poll_reloads_once_per_change(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    _write(cfg_path, {"ids": [2]})
    _bump_mtime(cfg_path)
    assert cfg.poll() is True
    assert cfg.current == {2}
    assert cfg.poll() is False
    assert cfg.reloads_ok == 1


def test_poll_logs_broken_save_once_not_every_tick(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    cfg_path.write_text("garbage")
    _bump_mtime(cfg_path)
    assert cfg.poll() is False
    assert cfg.current == {1}
    n = len(logs)
    assert cfg.poll() is False
    assert len(logs) == n              # no second complaint for the same mtime


def test_poll_picks_up_file_created_after_default_start(cfg_path, logs):
    cfg = ReloadableConfig(cfg_path, _parse_ids, default={9}, log=logs.append)
    cfg.load()
    assert cfg.poll() is False         # still absent
    _write(cfg_path, {"ids": [3]})
    assert cfg.poll() is True
    assert cfg.current == {3}


# ---------------------------------------------------------------------------
# install_sighup()
# ---------------------------------------------------------------------------

def test_sighup_reloads_under_asyncio(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()

    async def scenario():
        how = cfg.install_sighup()
        assert how == "asyncio"
        _write(cfg_path, {"ids": [1, 2]})
        os.kill(os.getpid(), signal.SIGHUP)
        # The handler runs as a loop callback; yield until it has.
        for _ in range(50):
            await asyncio.sleep(0.02)
            if cfg.reloads_ok:
                break
        asyncio.get_running_loop().remove_signal_handler(signal.SIGHUP)

    asyncio.run(scenario())
    assert cfg.current == {1, 2}
    assert any("SIGHUP" in line and "reloaded" in line for line in logs)


def test_sighup_falls_back_to_signal_module_without_loop(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()
    previous = signal.getsignal(signal.SIGHUP)
    try:
        assert cfg.install_sighup() == "signal"
        _write(cfg_path, {"ids": [5]})
        os.kill(os.getpid(), signal.SIGHUP)
        deadline = time.time() + 2
        while not cfg.reloads_ok and time.time() < deadline:
            time.sleep(0.01)
        assert cfg.current == {5}
    finally:
        signal.signal(signal.SIGHUP, previous)


def test_sighup_rejected_reload_keeps_config_and_process_alive(cfg_path, logs):
    _write(cfg_path, {"ids": [1]})
    cfg = ReloadableConfig(cfg_path, _parse_ids, default=set(), log=logs.append)
    cfg.load()

    async def scenario():
        cfg.install_sighup()
        cfg_path.write_text("garbage")
        os.kill(os.getpid(), signal.SIGHUP)
        for _ in range(50):
            await asyncio.sleep(0.02)
            if cfg.reloads_rejected:
                break
        asyncio.get_running_loop().remove_signal_handler(signal.SIGHUP)

    asyncio.run(scenario())            # a SIGHUP with a bad file must not kill us
    assert cfg.current == {1}
    assert cfg.reloads_rejected == 1


# ---------------------------------------------------------------------------
# int_keys / int_set
# ---------------------------------------------------------------------------

def test_int_keys_converts_string_ids():
    assert relay_config.int_keys({"123": "a", "456": "b"}) == {123: "a", 456: "b"}


def test_int_keys_rejects_non_object_and_bad_keys():
    with pytest.raises(ValueError):
        relay_config.int_keys(["123"])
    with pytest.raises(ValueError):
        relay_config.int_keys({"abc": "a"})


def test_int_set_accepts_ints_and_digit_strings_rejects_bools():
    assert relay_config.int_set([1, "2"]) == {1, 2}
    with pytest.raises(ValueError):
        relay_config.int_set([True])
    with pytest.raises(ValueError):
        relay_config.int_set("12")
