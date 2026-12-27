"""Tests for bin/setup-cli.py driven through a real pty with fake connectors."""
from __future__ import annotations

import importlib.util
import json
import os
import pty
import re
import select
import signal
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import setup_answers  # noqa: E402
from connectors import google as google_conn  # noqa: E402

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

FAKE_RUNNER = r"""
import importlib.util
import sys
from pathlib import Path

root = Path(sys.argv[1])
cli_args = sys.argv[2:]
sys.path.insert(0, str(root / "lib"))

from connectors import CheckResult, ConnectorError
from connectors import discord as discord_conn
from connectors import mail as mail_conn
from connectors import calendar as calendar_conn
from connectors import home_assistant as ha_conn
from connectors import notify as notify_conn
from connectors import github as github_conn

GOOD_TOKEN = "fake-good-discord-token"
BAD_TOKEN = "fake-bad-discord-token"

def fake_bot(token):
    if token == BAD_TOKEN:
        raise ConnectorError("Discord refused the bot token. Copy it again from the Developer Portal.")
    return {
        "bot_id": "1" * 18,
        "name": "HearthBot",
        "avatar_url": "",
        "message_content_intent": True,
    }

def fake_guilds(token):
    return [{"id": "2" * 18, "name": "Hearth Home"}]

def fake_channels(token, guild):
    return [{"id": "3" * 18, "name": "signals"}]

def fake_create_channel(token, guild, name):
    return {"id": "4" * 18, "name": name}

def fake_guild_owner(token, guild):
    return {"id": "5" * 18, "name": "Alex"}

discord_conn.bot = fake_bot
discord_conn.guilds = fake_guilds
discord_conn.channels = fake_channels
discord_conn.create_channel = fake_create_channel
discord_conn.guild_owner = fake_guild_owner
discord_conn.check = lambda answers: CheckResult(True, "Connected. The bot is HearthBot.")
mail_conn.check = lambda answers: CheckResult(True, "Connected. Mail is ready.")
calendar_conn.check = lambda answers: CheckResult(True, "Connected. 1 calendar found.")
ha_conn.check = lambda answers: CheckResult(True, "Connected to Home Assistant.")
notify_conn.check = lambda answers: CheckResult(True, "Alert sent.")
github_conn.check = lambda answers: CheckResult(True, "Connected to GitHub.")

spec = importlib.util.spec_from_file_location("setup_cli", root / "bin" / "setup-cli.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
# Also ensure the module's CONNECTOR_CHECKS dictionary points to our fakes.
mod.CONNECTOR_CHECKS.update({
    "discord": discord_conn.check,
    "mail": mail_conn.check,
    "calendar": calendar_conn.check,
    "home_assistant": ha_conn.check,
    "notify": notify_conn.check,
    "github": github_conn.check,
})
# Avoid calling a real claude binary if present on the test machine.
mod.shutil.which = lambda name: None
sys.exit(mod.main(cli_args))
"""


class PtySession:
    """Minimal pty driver with pattern waiting."""

    def __init__(self, tmp_path: Path, cli_args: list[str], extra_env: dict | None = None):
        runner = tmp_path / "fake_runner.py"
        runner.write_text(FAKE_RUNNER, encoding="utf-8")
        env = os.environ.copy()
        env["HOME"] = str(tmp_path / "home")
        env["XDG_CONFIG_HOME"] = str(tmp_path / "home" / ".config")
        env["TERM"] = "xterm"
        env["COLUMNS"] = "80"
        env["LINES"] = "24"
        if extra_env:
            env.update(extra_env)
        (tmp_path / "home").mkdir(parents=True, exist_ok=True)
        master_fd, slave_fd = pty.openpty()
        # Set 80x24 window size explicitly on the pty.
        import fcntl
        import struct
        import termios

        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))

        def _setup_ctty():
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

        self.master_fd = master_fd
        self.proc = subprocess.Popen(
            [sys.executable, str(runner), str(ROOT), *cli_args],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            preexec_fn=_setup_ctty,
            close_fds=True,
        )
        os.close(slave_fd)
        self.buf = ""

    def wait_prompt(self, label: str, prompt: str = "> ", timeout: float = 8.0) -> str:
        """Wait for a field label followed by its actual input prompt."""
        self.wait_for(re.escape(label) + r"[\s\S]*?" + re.escape(prompt), timeout=timeout)
        return self.buf

    def wait_for(self, pattern: str, timeout: float = 8.0) -> str:
        deadline = time.monotonic() + timeout
        rx = re.compile(pattern)
        while time.monotonic() < deadline:
            if rx.search(self.buf):
                return self.buf
            ready, _, _ = select.select([self.master_fd], [], [], 0.1)
            if ready:
                try:
                    data = os.read(self.master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self.buf += data.decode("utf-8", errors="replace")
            elif self.proc.poll() is not None:
                break
        if rx.search(self.buf):
            return self.buf
        raise AssertionError(f"Timed out waiting for {pattern!r}.\nOutput so far:\n{self.buf[-2000:]}")

    def wait_for_new(self, pattern: str, start: int, timeout: float = 8.0) -> str:
        deadline = time.monotonic() + timeout
        rx = re.compile(pattern)
        while time.monotonic() < deadline:
            if rx.search(self.buf[start:]):
                return self.buf
            ready, _, _ = select.select([self.master_fd], [], [], 0.1)
            if ready:
                try:
                    data = os.read(self.master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self.buf += data.decode("utf-8", errors="replace")
            elif self.proc.poll() is not None:
                break
        if rx.search(self.buf[start:]):
            return self.buf
        raise AssertionError(f"Timed out waiting for {pattern!r}.\nOutput so far:\n{self.buf[-2000:]}")

    def send(self, text: str) -> None:
        os.write(self.master_fd, text.encode("utf-8"))

    def sendline(self, line: str = "") -> None:
        self.send(line + "\n")

    def interrupt(self, timeout: float = 8.0) -> None:
        """Press Ctrl-C, and again each second while the program still runs."""
        deadline = time.monotonic() + timeout
        while self.proc.poll() is None and time.monotonic() < deadline:
            try:
                self.send("\x03")
            except OSError:
                return
            again = time.monotonic() + 1.0
            while self.proc.poll() is None and time.monotonic() < again:
                if select.select([self.master_fd], [], [], 0.05)[0]:
                    try:
                        self.buf += os.read(self.master_fd, 4096).decode("utf-8", errors="replace")
                    except OSError:
                        return

    def finish(self, timeout: float = 8.0) -> tuple[int, str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.master_fd], [], [], 0.1)
            if ready:
                try:
                    data = os.read(self.master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self.buf += data.decode("utf-8", errors="replace")
            elif self.proc.poll() is not None:
                break
        rc = self.proc.wait(timeout=timeout)
        os.close(self.master_fd)
        return rc, self.buf

    def close(self) -> None:
        try:
            os.close(self.master_fd)
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


def _answers_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _wait_secret(s: PtySession, label: str, start: int = 0) -> None:
    s.wait_for_new(re.escape(label) + r"[\s\S]*?> ", start)
    time.sleep(0.05)


def _walk_required_happy(s: PtySession) -> None:
    s.wait_for("Press Enter to begin...")
    s.sendline("")
    # about
    s.wait_for(r"Your name[\s\S]*?> ")
    s.sendline("Alex")
    s.wait_for(r"Where you live[\s\S]*?> ")
    s.sendline("Portland, OR")
    s.wait_for(r"Time zone[\s\S]*?> ")
    s.sendline("UTC")
    s.wait_for(r"Who else is at home\?[\s\S]*?Line 1")
    s.sendline("")
    s.wait_for(r"What should it help with\?[\s\S]*?Numbers separated by commas")
    s.sendline("")
    s.wait_for(r"Anything else\?[\s\S]*?Line 1")
    s.sendline("")
    # assistant
    s.wait_for(r"Name \(required\)[\s\S]*?> ")
    s.sendline("Hearth")
    s.wait_for(r"How should it talk\?[\s\S]*?Choose 1-4: ")
    s.sendline("")
    s.wait_for(r"In your own words[\s\S]*?Line 1")
    s.sendline("")
    s.wait_for(r"Before it changes something for you[\s\S]*?Choose 1-2: ")
    s.sendline("")
    # claude
    s.wait_for(r"\[p\]aste token, Enter keeps current, \[b\] back: ")
    pos = len(s.buf)
    s.sendline("p")
    _wait_secret(s, "Claude token", pos)
    s.sendline("sk-ant-oat01-example-secret-value")
    s.wait_for(r"Model for your assistant[\s\S]*?Choose 1-3: ")
    s.sendline("")
    s.wait_for(r"Model for the monitor[\s\S]*?Choose 1-3: ")
    s.sendline("")
    # discord
    _wait_secret(s, "Bot token", len(s.buf))
    s.sendline("fake-good-discord-token")
    s.wait_for("Bot found: HearthBot")
    s.wait_for(r"Press Enter after adding the bot.*: ")
    s.sendline("")
    s.wait_for(r"Choose your Discord server[\s\S]*?Select \[b back\]: ")
    s.sendline("1")
    s.wait_for(r"Choose the #general channel[\s\S]*?Select \[b back\]: ")
    s.sendline("c")  # create #general
    s.wait_for("Created #general")
    s.wait_for(r"Choose the #signals channel[\s\S]*?Select \[b back\]: ")
    s.sendline("1")
    s.wait_for(r"Choose the #staff channel[\s\S]*?Select \[Enter to skip, b back\]: ")
    s.sendline("")  # skip optional staff
    s.wait_for(r"Server owner is Alex\. Is this you\? \[Y/n\]: ")
    s.sendline("y")
    s.wait_for("Connected. The bot is HearthBot.")


def test_full_run_answers_only(tmp_path: Path):
    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        _walk_required_happy(s)
        # optional menu -> configure mail (2)
        s.wait_for(r"Section number, 'd' for review, or 'b' to go back: ")
        pos = len(s.buf)
        s.sendline("2")
        s.wait_for_new(r"Mail provider[\s\S]*?Choose 1-6: ", pos)
        pos = len(s.buf)
        s.sendline("2")  # gmail
        s.wait_for_new(r"Mail address[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("alex@example.com")
        _wait_secret(s, "App password", pos)
        pos = len(s.buf)
        s.sendline("example-app-password")
        s.wait_for_new(r"What Karakos may do[\s\S]*?Choose 1-3: ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new("Connected. Mail is ready.", pos)
        # back at optional menu -> verify Mail shows connected
        s.wait_for_new(r"2\) Mail: connected[\s\S]*?Section number, 'd' for review, or 'b' to go back: ", pos)
        pos = len(s.buf)
        s.sendline("d")
        # review page: secrets must be shown as "set", never raw value
        s.wait_for_new(r"Review settings[\s\S]*?Enter to write", pos)
        assert "fake-good-discord-token" not in s.buf
        assert "sk-ant-oat01-example-secret-value" not in s.buf
        assert "example-app-password" not in s.buf
        s.sendline("")
        rc, output = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 0
    assert ANSI_RE.search(output) is None
    assert _answers_mode(out_file) == 0o600
    loaded, errors = setup_answers.load(out_file)
    assert errors == [], errors
    assert loaded["system_name"] == "Hearth"
    assert loaded["owner_name"] == "Alex"
    assert loaded["channel_general"] == "4" * 18
    assert loaded["owner_discord_id"] == "5" * 18
    assert loaded["mail_provider"] == "gmail"


def test_back_navigation(tmp_path: Path):
    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        s.wait_for("Press Enter to begin...")
        s.sendline("")
        s.wait_for(r"Your name[\s\S]*?> ")
        pos = len(s.buf)
        s.sendline("OldName")
        s.wait_for_new(r"Where you live[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("b")  # back to owner_name
        s.wait_for_new(r"Your name[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Alex")
        s.wait_for_new(r"Where you live[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Portland, OR")
        s.wait_for_new(r"Time zone[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("UTC")
        s.wait_for_new(r"Who else is at home\?[\s\S]*?Line 1", pos)
        s.interrupt()
        rc, _ = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 130
    state = tmp_path / "home" / ".config" / "karakos-setup" / "answers.json"
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["owner_name"] == "Alex"
    assert saved["location"] == "Portland, OR"


def test_skip_optional_section(tmp_path: Path):
    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        _walk_required_happy(s)
        s.wait_for(r"Section number, 'd' for review, or 'b' to go back: ")
        pos = len(s.buf)
        s.sendline("2")  # Mail
        s.wait_for_new(r"Mail provider[\s\S]*?Choose 1-6: ", pos)
        pos = len(s.buf)
        s.sendline("s")  # skip
        s.wait_for_new(r"2\) Mail: skipped[\s\S]*?Section number, 'd' for review, or 'b' to go back: ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Review settings[\s\S]*?Enter to write", pos)
        s.sendline("")
        rc, _ = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["mail_provider"] == "none"


def test_resume_saved_progress(tmp_path: Path):
    state = tmp_path / "home" / ".config" / "karakos-setup" / "answers.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"system_name": "Hearth", "owner_name": "Alex"}), encoding="utf-8")
    os.chmod(state, 0o600)

    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        s.wait_for(r"Resume where you left off\? \[Y/n\]: ")
        pos = len(s.buf)
        s.sendline("y")
        s.wait_for_new("Press Enter to begin...", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Now: Alex[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("")  # keep Alex
        s.wait_for_new(r"Where you live[\s\S]*?> ", pos)
        s.interrupt()
        rc, _ = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 130
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["system_name"] == "Hearth"
    assert saved["owner_name"] == "Alex"


def test_wrong_discord_token_then_fix(tmp_path: Path):
    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        s.wait_for("Press Enter to begin...")
        pos = len(s.buf)
        s.sendline("")
        # about
        s.wait_for_new(r"Your name[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Alex")
        s.wait_for_new(r"Where you live[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Time zone[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("UTC")
        s.wait_for_new(r"Who else is at home\?[\s\S]*?Line 1", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"What should it help with\?[\s\S]*?Numbers separated by commas", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Anything else\?[\s\S]*?Line 1", pos)
        pos = len(s.buf)
        s.sendline("")
        # assistant
        s.wait_for_new(r"Name \(required\)[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Hearth")
        s.wait_for_new(r"How should it talk\?[\s\S]*?Choose 1-4: ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"In your own words[\s\S]*?Line 1", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Before it changes something for you[\s\S]*?Choose 1-2: ", pos)
        pos = len(s.buf)
        s.sendline("")
        # claude
        s.wait_for_new(r"\[p\]aste token, Enter keeps current, \[b\] back: ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Go on without it for now\? \[y/N\]: ", pos)
        pos = len(s.buf)
        s.sendline("y")
        s.wait_for_new(r"Model for your assistant[\s\S]*?Choose 1-3: ", pos)
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Model for the monitor[\s\S]*?Choose 1-3: ", pos)
        pos = len(s.buf)
        s.sendline("")
        # discord: wrong token first
        _wait_secret(s, "Bot token", pos)
        pos = len(s.buf)
        s.sendline("fake-bad-discord-token")
        s.wait_for_new(r"Discord refused the bot token[\s\S]*?\[b\] back: ", pos)
        assert "fake-bad-discord-token" not in s.buf
        pos = len(s.buf)
        s.sendline("f")
        _wait_secret(s, "Bot token", pos)
        pos = len(s.buf)
        s.sendline("fake-good-discord-token")
        s.wait_for_new("Bot found: HearthBot", pos)
        s.wait_for_new(r"Press Enter after adding the bot.*: ", pos)
        s.interrupt()
        rc, _ = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 130
    state = tmp_path / "home" / ".config" / "karakos-setup" / "answers.json"
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["discord_bot_id"] == "1" * 18


def test_ctrl_c_keeps_progress(tmp_path: Path):
    out_file = tmp_path / "answers.json"
    s = PtySession(tmp_path, ["--answers-only", str(out_file)], extra_env={"NO_COLOR": "1"})
    try:
        s.wait_for("Press Enter to begin...")
        pos = len(s.buf)
        s.sendline("")
        s.wait_for_new(r"Your name[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Alex")
        s.wait_for_new(r"Where you live[\s\S]*?> ", pos)
        pos = len(s.buf)
        s.sendline("Portland")
        s.wait_for_new(r"Time zone[\s\S]*?> ", pos)
        s.interrupt()
        rc, output = s.finish()
    finally:
        if s.proc.poll() is None:
            s.close()

    assert rc == 130
    assert "progress was saved" in output.lower()
    state = tmp_path / "home" / ".config" / "karakos-setup" / "answers.json"
    assert state.is_file()
    assert _answers_mode(state) == 0o600
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["owner_name"] == "Alex"
    assert saved["location"] == "Portland"


def test_google_oauth_helpers():
    assert google_conn.scopes_for(False) == (google_conn.SCOPE_READONLY,)
    assert google_conn.scopes_for(True) == (google_conn.SCOPE_READONLY, google_conn.SCOPE_EVENTS)

    verifier, challenge = google_conn.pkce_pair()
    assert len(verifier) >= 43
    assert "=" not in challenge

    url = google_conn.auth_url("client-1", "state-abc", challenge, write=True)
    assert "code_challenge_method=S256" in url
    assert "state=state-abc" in url
    assert "calendar.events" in url

    # Loopback callback success
    port = 18793
    holder: dict = {}

    def _listen():
        try:
            holder["code"] = google_conn.wait_for_callback("expected-state", port=port, timeout=5.0)
        except Exception as exc:  # pragma: no cover - test helper
            holder["err"] = exc

    t = threading.Thread(target=_listen, daemon=True)
    t.start()
    time.sleep(0.15)
    with urllib.request.urlopen(
        f"http://127.0.0.1:{port}/oauth/google/callback?state=expected-state&code=auth-code-123"
    ) as resp:
        assert resp.status == 200
    t.join(timeout=3.0)
    assert holder.get("code") == "auth-code-123"

    # A wrong state is refused and does not end the wait for the real answer.
    holder2: dict = {}

    def _listen_again():
        holder2["code"] = google_conn.wait_for_callback("expected-state", port=port, timeout=5.0)

    t2 = threading.Thread(target=_listen_again, daemon=True)
    t2.start()
    time.sleep(0.15)
    base = f"http://127.0.0.1:{port}/oauth/google/callback"
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        urllib.request.urlopen(f"{base}?state=wrong-state&code=stolen")
    assert exc_info.value.code == 400
    urllib.request.urlopen(f"{base}?state=expected-state&code=right").close()
    t2.join(timeout=3.0)
    assert holder2.get("code") == "right"


def _module():
    spec = importlib.util.spec_from_file_location("setup_cli_unit", ROOT / "bin" / "setup-cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GOOD = {
    "system_name": "Hearth", "owner_name": "Alex", "discord_bot_token": "fake", "discord_bot_id": "1" * 18,
    "discord_server_id": "2" * 18, "channel_general": "3" * 18, "channel_signals": "4" * 18, "owner_discord_id": "5" * 18,
}


def test_problems_are_found_before_the_install_and_name_no_keys():
    cli = _module()
    assert cli._problems(GOOD) == []
    found = cli._problems({**GOOD, "owner_name": "", "discord_bot_token": ""})
    assert [title for title, _ in found] == ["About you", "Discord"]
    assert found[1][1] == "Bot token is missing."
    found = cli._problems({**GOOD, "mail_provider": "gmail"})
    assert all("_" not in text for _, text in found) and len(found) == 2


def test_skipping_a_section_leaves_it_as_it_was(tmp_path, monkeypatch):
    cli = _module()
    mail = next(s for s in cli.schema.SECTIONS if s.id == "mail")
    wizard = cli.Wizard({"mail_provider": "none"}, tmp_path / "answers.json")
    monkeypatch.setitem(cli.CONNECTOR_CHECKS, "mail", lambda a: cli.CheckResult(False, "Refused.", {}))
    replies = iter(["2", "alex@example.com", "1", "s"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "app-password")
    assert wizard.run_section(mail) == cli.NAV_SKIP
    assert wizard.answers["mail_provider"] == "none" and not wizard.answers["mail_password"]
    assert wizard._section_status(mail) == "skipped"
    assert cli._problems({**GOOD, **wizard.answers}) == []


def test_token_is_found_when_claude_wraps_to_the_terminal(tmp_path, monkeypatch):
    cli = _module()
    token = "sk-ant-oat01-" + "a1B2" * 25
    fake = tmp_path / "claude"
    fake.write_text(f"#!{sys.executable}\n"
                    "import os, textwrap\n"
                    f"print('\\n'.join(textwrap.wrap('{token}', os.get_terminal_size(1).columns)))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    with open(os.devnull) as nothing:
        monkeypatch.setattr(cli.sys, "stdin", nothing)
        assert cli._run_claude_setup_token() == token
