"""Tests for gen-audio.py. Run: python3 -m pytest skills/audio-gen/scripts/test_gen_audio.py -q

No torch here: the generators are monkeypatched, and ensure_venv is a no-op so
the tests never execv into ~/.venvs/audio-gen.
"""

import importlib.util
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

_SPEC_PATH = Path(os.path.abspath(__file__)).parent / "gen-audio.py"
_spec = importlib.util.spec_from_file_location("gen_audio", _SPEC_PATH)
gen_audio = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen_audio)

_REAL_ENSURE_VENV = gen_audio.ensure_venv


@pytest.fixture(autouse=True)
def no_reexec(monkeypatch):
    monkeypatch.setattr(gen_audio, "ensure_venv", lambda: None)


def test_seconds_zero_exits_2(tmp_path):
    with pytest.raises(SystemExit) as exc:
        gen_audio.main(["--kind", "music", "--prompt", "x", "--seconds", "0", str(tmp_path / "a.wav")])
    assert exc.value.code == 2


def test_seconds_31_exits_2(tmp_path):
    with pytest.raises(SystemExit) as exc:
        gen_audio.main(["--kind", "sfx", "--prompt", "x", "--seconds", "31", str(tmp_path / "a.wav")])
    assert exc.value.code == 2


def test_non_wav_out_exits_2(tmp_path):
    with pytest.raises(SystemExit) as exc:
        gen_audio.main(["--kind", "sfx", "--prompt", "x", str(tmp_path / "a.mp3")])
    assert exc.value.code == 2


def test_free_vram_mib_parses_nvidia_smi_output(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="9192\n"))
    assert gen_audio.free_vram_mib() == 9192


def test_free_vram_mib_none_on_failure(monkeypatch):
    def boom(*a, **k):
        raise subprocess.CalledProcessError(1, "nvidia-smi")

    monkeypatch.setattr(subprocess, "run", boom)
    assert gen_audio.free_vram_mib() is None


def test_main_exits_4_when_vram_short(tmp_path, monkeypatch):
    monkeypatch.setattr(gen_audio, "free_vram_mib", lambda: 1000)
    called = []
    monkeypatch.setattr(gen_audio, "generate_sfx", lambda *a: called.append(a))
    with pytest.raises(SystemExit) as exc:
        gen_audio.main(["--kind", "sfx", "--prompt", "door slam", str(tmp_path / "a.wav")])
    assert exc.value.code == 4
    assert called == []


def test_main_music_calls_generate_music_with_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(gen_audio, "free_vram_mib", lambda: 20000)
    music_calls = []
    sfx_calls = []
    monkeypatch.setattr(gen_audio, "generate_music", lambda *a: music_calls.append(a))
    monkeypatch.setattr(gen_audio, "generate_sfx", lambda *a: sfx_calls.append(a))
    out = str(tmp_path / "jingle.wav")
    assert gen_audio.main(["--kind", "music", "--prompt", "lofi beat", out]) == 0
    assert music_calls == [("lofi beat", 8.0, None, out)]
    assert sfx_calls == []


def test_ensure_venv_exits_3_when_venv_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(gen_audio.Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(SystemExit) as exc:
        _REAL_ENSURE_VENV()
    assert exc.value.code == 3
