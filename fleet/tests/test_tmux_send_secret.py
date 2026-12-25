"""Tests for bin/tmux-send-secret.sh against a real private tmux server."""
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

SCRIPT = Path(os.path.abspath(__file__)).parent.parent / "bin" / "tmux-send-secret.sh"
FAKE = "FAKE0123456789abcdefFAKE.Xy12Ab.zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")

# Wizards print a prompt, read one line with tty echo off, then echo it back
# in a format chosen by the test.
WIZARD_NOSPACE = (
    'stty -echo; printf "Discord bot token:"; read -r t; '
    'printf "\\nDiscord bot token:%s\\nDiscord bot user ID:" "$t"; read -r x'
)
WIZARD_SPLIT = (
    'stty -echo; printf "Discord bot token:"; read -r t; '
    'printf "\\nDiscord bot token:%s %s\\nDiscord bot user ID:" "${t:0:20}" "${t:20}"; read -r x'
)


@pytest.fixture
def sock():
    name = "tss-" + uuid.uuid4().hex[:10]
    yield name
    subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True)


def start_wizard(sock, cmd, width=None):
    args = ["tmux", "-L", sock, "new-session", "-d", "-s", "setup"]
    if width:
        args += ["-x", str(width), "-y", "24"]
    subprocess.run(args + ["bash", "-c", cmd], check=True)
    for _ in range(50):  # wait for the prompt, no sleep
        out = subprocess.run(["tmux", "-L", sock, "capture-pane", "-p", "-t", "setup"],
                             capture_output=True, text=True).stdout
        if "token:" in out:
            return
        time.sleep(0.1)
    raise AssertionError("wizard never showed prompt")


def run(sock, args, **kw):
    env = dict(os.environ, TMUX_SEND_SECRET_SOCKET=sock)
    return subprocess.run(["bash", str(SCRIPT)] + args, capture_output=True,
                          text=True, env=env, **kw)


def windows(v, n=12):
    return [v[i:i + n] for i in range(len(v) - n + 1)]


def test_nospace_echo_is_masked(sock, tmp_path):
    f = tmp_path / "tok"
    f.write_text(FAKE + "\n")
    start_wizard(sock, WIZARD_NOSPACE)
    r = run(sock, ["--target", "setup", "--file", str(f), "--wait", "1"])
    assert r.returncode == 0
    assert FAKE not in r.stdout + r.stderr
    assert "<secret>" in r.stdout
    assert "token:<secret>" in r.stdout


def test_wrapped_value_never_leaks(sock, tmp_path):
    f = tmp_path / "tok"
    f.write_text(FAKE)
    start_wizard(sock, WIZARD_NOSPACE, width=40)
    r = run(sock, ["--target", "setup", "--file", str(f), "--wait", "1"])
    out = r.stdout + r.stderr
    assert r.returncode == 0
    assert FAKE not in out
    assert not any(w in out for w in windows(FAKE))
    assert "<secret>" in out or "withheld" in out


def test_fail_closed_when_fragment_survives(sock, tmp_path):
    f = tmp_path / "tok"
    f.write_text(FAKE)
    start_wizard(sock, WIZARD_SPLIT)
    r = run(sock, ["--target", "setup", "--file", str(f), "--wait", "1"])
    out = r.stdout + r.stderr
    assert r.returncode == 0
    assert "pane output withheld" in out
    assert "token:" not in out
    assert not any(w in out for w in windows(FAKE))


def test_env_file_quoted_value_and_missing_key(sock, tmp_path):
    env = tmp_path / "x.env"
    env.write_text(f'OTHER=1\nTOK="{FAKE}"\n')
    start_wizard(sock, WIZARD_NOSPACE)
    r = run(sock, ["--target", "setup", "--env-file", str(env), "--key", "TOK", "--wait", "1"])
    assert r.returncode == 0
    assert FAKE not in r.stdout + r.stderr
    assert "token:<secret>" in r.stdout

    r = run(sock, ["--target", "setup", "--env-file", str(env), "--key", "NOPE_KEY"])
    assert r.returncode == 2
    assert "NOPE_KEY" in r.stderr
    assert FAKE not in r.stdout + r.stderr
