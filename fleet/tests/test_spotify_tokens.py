"""Two programs that renew the Spotify sign-in at once must use the refresh token only once."""

import os
import importlib.util
import json
import threading
import time
from pathlib import Path

SPOTIFY_SCRIPT = Path(os.path.abspath(__file__)).parents[1] / "skills" / "spotify" / "scripts" / "spotify.py"


def _load(tmp_path):
    spec = importlib.util.spec_from_file_location("spotify_skill_tokens", SPOTIFY_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.TOKENS_FILE = tmp_path / "tokens.json"
    return mod


def _expired(mod):
    mod.TOKENS_FILE.write_text(json.dumps({"access_token": "old", "refresh_token": "r1", "expires_at": 0}))


def test_second_renewal_waits_and_reuses_the_first(tmp_path, monkeypatch):
    mods = [_load(tmp_path), _load(tmp_path)]  # two copies stand in for two programs
    _expired(mods[0])
    used = []

    def renew(mod):
        def run(tokens):
            used.append(tokens["refresh_token"])
            time.sleep(0.2)
            tokens.update(access_token="new", refresh_token="r2", expires_at=time.time() + 3600)
            mod.save_tokens(tokens)
            return tokens
        return run

    got = []
    for mod in mods:
        monkeypatch.setattr(mod, "refresh_access_token", renew(mod))
    threads = [threading.Thread(target=lambda m=mod: got.append(m.get_valid_token())) for mod in mods]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert got == ["new", "new"]
    assert used == ["r1"]


def test_failed_renewal_keeps_the_saved_sign_in(tmp_path, monkeypatch):
    mod = _load(tmp_path)
    _expired(mod)
    monkeypatch.setattr(mod, "refresh_access_token", lambda tokens: None)
    assert mod.get_valid_token() is None
    assert mod.load_tokens()["refresh_token"] == "r1"


def test_save_is_private_and_leaves_no_partial_file(tmp_path):
    mod = _load(tmp_path)
    mod.save_tokens({"access_token": "a"})
    assert mod.TOKENS_FILE.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["tokens.json"]
