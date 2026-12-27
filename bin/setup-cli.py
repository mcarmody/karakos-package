#!/usr/bin/env python3
"""Interactive terminal setup wizard for Karakos.

Uses the same sections, fields, order, help text and connector checks as the
browser wizard (``lib/settings_schema.py``, ``lib/setup_answers.py`` and
``lib/connectors/``). Standard library only.

Usage:
    python3 bin/setup-cli.py
    python3 bin/setup-cli.py --answers-only answers.json
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import getpass
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import textwrap
import tty
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import connectors  # noqa: E402
from connectors import (  # noqa: E402
    CheckResult,
    ConnectorError,
    calendar as calendar_conn,
    discord as discord_conn,
    github as github_conn,
    google as google_conn,
    home_assistant as ha_conn,
    mail as mail_conn,
    notify as notify_conn,
)
import settings_schema as schema  # noqa: E402
import setup_answers  # noqa: E402

CONNECTOR_CHECKS: dict[str, Callable[[dict], CheckResult]] = {
    "discord": discord_conn.check,
    "mail": mail_conn.check,
    "calendar": calendar_conn.check,
    "home_assistant": ha_conn.check,
    "notify": notify_conn.check,
    "github": github_conn.check,
}

NAV_NEXT = "next"
NAV_BACK = "back"
NAV_SKIP = "skip"

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CLAUDE_TOKEN_RE = re.compile(r"(sk-ant-oat[A-Za-z0-9_\-]{10,})")


def _use_color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _style(text: str, code: str) -> str:
    if not _use_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def _bold(text: str) -> str:
    return _style(text, "1")


def _green(text: str) -> str:
    return _style(text, "32")


def _yellow(text: str) -> str:
    return _style(text, "33")


def _red(text: str) -> str:
    return _style(text, "31")


def _cyan(text: str) -> str:
    return _style(text, "36")


def _dim(text: str) -> str:
    return _style(text, "2")


def _width() -> int:
    cols = shutil.get_terminal_size((80, 24)).columns
    return max(40, min(cols, 80))


def _print_wrapped(text: str, indent: str = "", subsequent_indent: str = "") -> None:
    w = _width()
    for para in text.splitlines() or [""]:
        if not para.strip():
            print()
            continue
        lines = textwrap.wrap(
            para,
            width=w,
            initial_indent=indent,
            subsequent_indent=subsequent_indent or indent,
            break_long_words=False,
            break_on_hyphens=False,
        )
        for line in lines:
            print(line)


def _rule(title: str = "") -> None:
    w = _width()
    if title:
        prefix = f"-- {title} "
        fill = "-" * max(2, w - len(prefix))
        print(_bold(_cyan(prefix + fill)))
    else:
        print(_dim("-" * w))


def progress_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "karakos-setup" / "answers.json"
    return Path.home() / ".config" / "karakos-setup" / "answers.json"


def save_json_0600(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".answers-", dir=str(path.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_name, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_progress(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): "" if v is None else str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        pass
    return {}


def _read_line(prompt: str, *, secret: bool = False) -> str:
    if secret:
        return getpass.getpass(prompt)
    return input(prompt)


def _plain_error(err: str) -> str:
    """The answers module names keys; a person knows the label."""
    def label(match):
        field = schema.field_by_key(match.group(1))
        return field.label if field else match.group(0)
    text = re.sub(r" \(or '[a-z0-9_]+_env'\)$", "", err)
    text = re.sub(r"'([a-z0-9]+(?:_[a-z0-9]+)+)'", label, text)
    text = re.sub(r"\b([a-z0-9]+(?:_[a-z0-9]+)+)\b", label, text)
    text = re.sub(r"^missing required field (.+)$", r"\1 is missing", text)
    return text[:1].upper() + text[1:] + "."


def _format_current(field: schema.Field, value: str) -> str:
    if schema.is_secret(field):
        return "set" if value else "not set"
    if not value:
        if not field.default:
            return "not set"
        value = field.default
    if field.type == "choice":
        for k, label in field.choices:
            if k == value:
                return label
    if field.type == "bool":
        return "yes" if value == "true" else "no"
    if field.type in ("multiline", "chips"):
        return ", ".join(line for line in value.split("\n") if line)
    if field.type == "agents":
        items, _ = setup_answers.parse_extra_agents(value)
        return ", ".join(str(a.get("name", "")) for a in (items or []) if a.get("name")) or "none"
    return value


def _validate_single_field(field: schema.Field, answers: dict) -> str:
    val = answers.get(field.key, "")
    if not val:
        if field.required and schema.is_visible(field, answers):
            return f"{field.label} is required."
        return ""
    candidate = {f.key: answers.get(f.key, "") for f in schema.iter_fields()}
    # Ensure required unrelated fields don't block this field's format check.
    for other in schema.iter_fields():
        if other.key != field.key and not candidate.get(other.key):
            candidate[other.key] = other.default or ""
    errors = setup_answers.validate(candidate)
    needle = f"'{field.key}'"
    for err in errors:
        if needle in err:
            return _plain_error(err)
    return ""


def _clearable(field: schema.Field) -> bool:
    return not field.required and field.type not in ("choice", "bool")


def _show_more_help(field: schema.Field) -> None:
    print()
    _print_wrapped(f"Help for {field.label}:", indent="  ")
    if field.help:
        _print_wrapped(field.help, indent="    ")
    if field.required:
        _print_wrapped("This setting is required.", indent="    ")
    if field.default:
        _print_wrapped(f"Default: {_format_current(field, field.default)}", indent="    ")
    if field.link:
        _print_wrapped(f"Where to find it: {field.link}", indent="    ")
    if field.type == "choice" and field.choices:
        _print_wrapped("Options:", indent="    ")
        for idx, (k, label) in enumerate(field.choices, 1):
            _print_wrapped(f"{idx}) {label}", indent="      ")
    elif field.type == "bool":
        _print_wrapped("Enter y (yes) or n (no).", indent="    ")
    elif field.type == "snowflake":
        _print_wrapped("A Discord ID is 15 to 25 digits.", indent="    ")
    elif field.type == "multiline":
        _print_wrapped("Enter one item per line. Leave a line blank to finish.", indent="    ")
    if _clearable(field):
        _print_wrapped("Enter - to clear the value.", indent="    ")
    print()


def prompt_field(field: schema.Field, answers: dict, *, optional_section: bool = False) -> tuple[str, str]:
    """Prompt for one field. Returns (nav, value_to_store)."""
    current = answers.get(field.key, "")
    default = field.default
    effective = current if current != "" else default
    is_sec = schema.is_secret(field)

    print()
    req_tag = " (required)" if field.required else ""
    print(_bold(f"{field.label}{req_tag}"))
    if field.help:
        _print_wrapped(field.help, indent="  ")
    if field.link:
        _print_wrapped(f"Get it at: {field.link}", indent="  ")
    if is_sec:
        status = "set" if current else "not set"
        _print_wrapped(f"Current: {status}", indent="  ")
    elif effective != "":
        _print_wrapped(f"{'Now' if current else 'Default'}: {_format_current(field, effective)}", indent="  ")

    hint_parts = ["Enter keeps it" if effective else "Enter leaves it empty" if not field.required else "Type a value", "? help", "b back"]
    if optional_section:
        hint_parts.append("s skip section")
    _print_wrapped("[" + ", ".join(hint_parts) + "]", indent="  ")

    if field.type == "choice":
        for idx, (k, label) in enumerate(field.choices, 1):
            mark = " *" if k == effective else ""
            _print_wrapped(f"{idx}) {label}{mark}", indent="  ")
    elif field.type == "chips":
        selected = {ln.strip() for ln in effective.split("\n") if ln.strip()}
        for idx, (k, label) in enumerate(field.choices, 1):
            mark = " *" if k in selected else ""
            _print_wrapped(f"{idx}) {label}{mark}", indent="  ")

    while True:
        if field.type == "chips":
            raw = _read_line("  Numbers separated by commas (Enter keeps, - clears): ").strip()
            if raw == "?":
                _show_more_help(field)
                continue
            if raw.lower() == "b":
                return NAV_BACK, current
            if optional_section and raw.lower() == "s":
                return NAV_SKIP, current
            if raw == "":
                return NAV_NEXT, current
            if raw == "-":
                return NAV_NEXT, ""
            picked = []
            bad = False
            for part in raw.split(","):
                part = part.strip()
                if not part:
                    continue
                if part.isdigit() and 1 <= int(part) <= len(field.choices):
                    val = field.choices[int(part) - 1][0]
                    if val not in picked:
                        picked.append(val)
                else:
                    bad = True
                    break
            if bad:
                print(_red(f"  Enter numbers from 1 to {len(field.choices)}, separated by commas."))
                continue
            return NAV_NEXT, "\n".join(picked)

        if field.type == "agents":
            existing, _ = setup_answers.parse_extra_agents(current)
            agents = list(existing or [])
            if agents:
                _print_wrapped("Current extra agents: " + ", ".join(a.get("name", "") for a in agents), indent="  ")
            if not _prompt_yes_no("  Add an extra agent?", default=False):
                return NAV_NEXT, json.dumps(agents) if agents else ""
            while True:
                name = _read_line("  Agent name (blank finishes): ").strip()
                if not name:
                    break
                if name.lower() == "b":
                    return NAV_BACK, current
                slug = setup_answers.slugify_agent_name(name)
                if not slug:
                    print(_red("  Use letters or digits in the agent name."))
                    continue
                if any(setup_answers.slugify_agent_name(a.get("name", "")) == slug for a in agents):
                    print(_red(f"  '{name}' is already added."))
                    continue
                job = _read_line("  What is its job? ").strip()
                if not job:
                    print(_red("  Describe what this agent should do."))
                    continue
                voice = _read_line("  Voice (blank = like main, or plain/warm/dry/formal): ").strip().lower()
                agents.append({"name": name, "job": job, "voice": voice})
                if not _prompt_yes_no("  Add another extra agent?", default=False):
                    break
            return NAV_NEXT, json.dumps(agents) if agents else ""

        if field.type == "multiline":
            prompt_str = "  Line 1 (blank keeps current): " if current else "  Line 1 (blank finishes): "
            first = _read_line(prompt_str, secret=is_sec)
            stripped = first.strip()
            if stripped == "?":
                _show_more_help(field)
                continue
            if stripped.lower() == "b":
                return NAV_BACK, current
            if optional_section and stripped.lower() == "s":
                return NAV_SKIP, current
            if stripped == "":
                return NAV_NEXT, current
            if stripped == "-":
                return NAV_NEXT, ""
            lines = [stripped]
            while True:
                nxt = _read_line(f"  Line {len(lines) + 1} (blank finishes): ", secret=is_sec).strip()
                if not nxt:
                    break
                lines.append(nxt)
            return NAV_NEXT, "\n".join(lines)

        if field.type == "bool":
            yn = "Y/n" if effective == "true" else "y/N"
            raw = _read_line(f"  Choice [{yn}]: ").strip()
        elif field.type == "choice":
            raw = _read_line(f"  Choose 1-{len(field.choices)}: ").strip()
        else:
            raw = _read_line("  > ", secret=is_sec).strip()

        if raw == "?":
            _show_more_help(field)
            continue
        if raw.lower() == "b":
            return NAV_BACK, current
        if optional_section and raw.lower() == "s":
            return NAV_SKIP, current
        if raw == "":
            val = current if current != "" else default
            if field.required and not val:
                print(_red("  This value is required."))
                continue
            return NAV_NEXT, val

        if raw == "-" and _clearable(field):
            return NAV_NEXT, ""

        if field.type == "bool":
            low = raw.lower()
            if low in ("y", "yes", "true", "1"):
                return NAV_NEXT, "true"
            if low in ("n", "no", "false", "0"):
                return NAV_NEXT, "false"
            print(_red("  Please enter y or n."))
            continue

        if field.type == "choice":
            selected = None
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(field.choices):
                    selected = field.choices[idx - 1][0]
            else:
                for k, _ in field.choices:
                    if raw.lower() == k.lower():
                        selected = k
                        break
            if selected is None:
                print(_red(f"  Enter a number from 1 to {len(field.choices)}."))
                continue
            return NAV_NEXT, selected

        probe = dict(answers)
        probe[field.key] = raw
        err = _validate_single_field(field, probe)
        if err:
            print(_red(f"  {err}"))
            continue
        return NAV_NEXT, raw


def _prompt_yes_no(question: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"{question} [{hint}]: ").strip().lower()
        if raw == "":
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print(_red("Please enter y or n."))


def _run_claude_setup_token() -> str:
    """Run ``claude setup-token`` in a pty so the user can interact with it."""
    if shutil.which("claude") is None:
        print(_yellow("  The 'claude' command was not found on PATH."))
        return ""
    print()
    _print_wrapped("Starting 'claude setup-token' in this terminal...", indent="  ")
    collected = bytearray()

    def _run_pty() -> int:
        master_fd, slave_fd = pty.openpty()
        # Very wide: at 80 columns the program breaks the token and the sign-in
        # address over several lines, and neither can be copied or found.
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
        proc = subprocess.Popen(
            ["claude", "setup-token"],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
        )
        os.close(slave_fd)
        stdin_fd = sys.stdin.fileno()
        is_tty = sys.stdin.isatty()
        old_attrs = termios.tcgetattr(stdin_fd) if is_tty else None
        try:
            if is_tty:
                tty.setraw(stdin_fd)
            while True:
                fds = [master_fd]
                if is_tty:
                    fds.append(stdin_fd)
                try:
                    ready, _, _ = select.select(fds, [], [], 0.2)
                except OSError:
                    break
                if master_fd in ready:
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    collected.extend(chunk)
                    os.write(sys.stdout.fileno(), chunk)
                if stdin_fd in ready:
                    try:
                        user_data = os.read(stdin_fd, 1024)
                    except OSError:
                        break
                    if not user_data:
                        break
                    os.write(master_fd, user_data)
                if proc.poll() is not None and not ready:
                    break
        finally:
            if old_attrs is not None:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_attrs)
            os.close(master_fd)
        return proc.wait()

    try:
        rc = _run_pty()
    except (OSError, subprocess.SubprocessError) as exc:
        print(_red(f"  Could not run 'claude setup-token': {type(exc).__name__}"))
        return ""
    print()
    if rc != 0:
        print(_yellow(f"  'claude setup-token' exited with code {rc}."))
    clean = _ANSI_RE.sub("", collected.decode("utf-8", errors="replace"))
    match = _CLAUDE_TOKEN_RE.search(clean)
    if match:
        print(_green("  Token captured."))
        return match.group(1)
    return ""


class Wizard:
    def __init__(self, answers: dict, state_path: Path):
        self.answers = answers
        self.state_path = state_path
        self.check_results: dict[str, CheckResult] = {}
        self.skipped_optional: set[str] = set()

    def save(self) -> None:
        save_json_0600(self.state_path, self.answers)

    def _run_check_prompt(self, section: schema.Section) -> str:
        """Run section connector check. Returns 'ok', 'fix', 'skip', or 'keep'."""
        check_fn = CONNECTOR_CHECKS.get(section.check)
        if not check_fn:
            return "ok"
        print()
        print(_dim(f"  Checking {section.title}..."))
        result = check_fn(self.answers)
        self.check_results[section.id] = result
        if result.ok:
            print(_green(f"  OK: {result.message}"))
            return "ok"
        print(_red(f"  Check failed: {result.message}"))
        skip_word = "[s]kip this section, " if section.optional else ""
        while True:
            raw = input(f"  What next? [f]ix, {skip_word}[k]eep anyway: ").strip().lower()
            if raw in ("f", "fix", ""):
                return "fix"
            if raw in ("s", "skip") and section.optional:
                return "skip"
            if raw in ("k", "keep"):
                return "keep"
            print(_red("  Please enter one of the letters in brackets."))

    def run_welcome(self) -> None:
        print()
        _rule("Karakos Setup Wizard")
        _print_wrapped(
            "Welcome. This wizard asks for the settings needed to run Karakos. "
            "Required sections come first, followed by optional integrations "
            "you can configure in any order."
        )
        print()
        _print_wrapped(f"Progress is saved to: {self.state_path}")
        _print_wrapped("Press Ctrl-C at any time to stop and resume later.")
        print()
        print(_bold("Required sections:"))
        for i, sec in enumerate((s for s in schema.SECTIONS if not s.optional), 1):
            print(f"  {i}. {sec.title}")
        print()
        print(_bold("Optional sections:"))
        for sec in (s for s in schema.SECTIONS if s.optional):
            print(f"  - {sec.title}")
        print()
        input("Press Enter to begin...")

    def run_claude_section(self, section: schema.Section) -> str:
        print()
        _rule(section.title)
        _print_wrapped(section.intro)
        token_field = schema.field_by_key("claude_oauth_token")
        assert token_field is not None

        while True:
            cur = self.answers.get("claude_oauth_token", "")
            print()
            print(_bold(token_field.label))
            _print_wrapped(token_field.help, indent="  ")
            _print_wrapped(f"Current: {'set' if cur else 'not set'}", indent="  ")
            if shutil.which("claude") is not None:
                raw = input(
                    "  [r]un 'claude setup-token', [p]aste token, Enter keeps current, [b] back: "
                ).strip().lower()
            else:
                raw = input(
                    "  [p]aste token, Enter keeps current, [b] back: "
                ).strip().lower()
            if raw == "b":
                return NAV_BACK
            if raw == "r" and shutil.which("claude") is not None:
                token = _run_claude_setup_token()
                if token:
                    self.answers["claude_oauth_token"] = token
                    self.save()
                    break
                print(_yellow("  No token detected automatically. You can paste it now."))
                nav, val = prompt_field(token_field, self.answers)
                if nav == NAV_BACK:
                    continue
                self.answers["claude_oauth_token"] = val
                self.save()
                break
            if raw == "p":
                nav, val = prompt_field(token_field, self.answers)
                if nav == NAV_BACK:
                    continue
                self.answers["claude_oauth_token"] = val
                self.save()
                break
            if raw == "":
                if cur or (Path.home() / ".claude" / ".credentials.json").is_file():
                    break
                _print_wrapped("Karakos cannot answer without a Claude sign-in.", indent="  ")
                if _prompt_yes_no("  Go on without it for now?", default=False):
                    break
                continue
            if raw == "?":
                _show_more_help(token_field)
                continue
            print(_red("  Please choose a listed option."))

        rest = [f for f in section.fields if f.key != "claude_oauth_token"]
        return self._run_field_list(rest, optional_section=False)

    def _pick_from_list(self, heading: str, items: list[dict], *,
                        allow_create: str = "", optional: bool = False) -> tuple[str, str]:
        """Choose an item by number. Returns (nav, selected_id)."""
        print()
        print(_bold(heading))
        for idx, item in enumerate(items, 1):
            print(f"  {idx}) {item['name']} ({item['id']})")
        if allow_create:
            print(f"  c) Create #{allow_create}")
        hint = "Enter to skip, " if optional else ""
        hint += "b back"
        while True:
            raw = input(f"  Select [{hint}]: ").strip()
            if raw.lower() == "b":
                return NAV_BACK, ""
            if optional and raw == "":
                return NAV_NEXT, ""
            if allow_create and raw.lower() == "c":
                return "create", ""
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(items):
                    return NAV_NEXT, items[idx - 1]["id"]
            print(_red("  Enter a number from the list."))

    def run_discord_section(self, section: schema.Section) -> str:
        print()
        _rule(section.title)
        _print_wrapped(section.intro)
        token_field = schema.field_by_key("discord_bot_token")
        assert token_field is not None

        while True:
            nav, token = prompt_field(token_field, self.answers)
            if nav == NAV_BACK:
                return NAV_BACK
            if not token:
                print(_red("  A bot token is required."))
                continue
            self.answers["discord_bot_token"] = token
            self.save()

            try:
                info = discord_conn.bot(token)
            except ConnectorError as exc:
                print(_red(f"  Discord check failed: {exc}"))
                choice = input("  What next? [f]ix token, [m]anual IDs, [b] back: ").strip().lower()
                if choice in ("b", "back"):
                    return NAV_BACK
                if choice in ("m", "manual"):
                    rest = [f for f in section.fields if f.key != "discord_bot_token"]
                    return self._run_field_list(rest, optional_section=False)
                continue

            self.answers["discord_bot_id"] = info["bot_id"]
            self.save()
            print(_green(f"  Bot found: {info['name']}"))
            if not info.get("message_content_intent"):
                print()
                _print_wrapped(
                    "Warning: Message Content Intent is off for this bot. "
                    "Turn it on in the Discord Developer Portal under Bot.",
                    indent="  ",
                )
            invite = discord_conn.invite_url(info["bot_id"])
            print()
            _print_wrapped("Invite the bot to your server using this link:", indent="  ")
            print(f"    {invite}")
            go = input("  Press Enter after adding the bot (or 'b' to go back): ").strip().lower()
            if go == "b":
                continue

            # Select server
            guild_id = ""
            while not guild_id:
                try:
                    guild_list = discord_conn.guilds(token)
                except ConnectorError as exc:
                    print(_red(f"  Could not list servers: {exc}"))
                    guild_list = []
                if not guild_list:
                    _print_wrapped(
                        "The bot is not in any server yet. Open the invite link above, "
                        "add it to a server, then press Enter to check again.",
                        indent="  ",
                    )
                    retry = input("  Press Enter to retry (or 'b' to go back): ").strip().lower()
                    if retry == "b":
                        return NAV_BACK
                    continue
                gnav, chosen = self._pick_from_list("Choose your Discord server:", guild_list)
                if gnav == NAV_BACK:
                    return NAV_BACK
                guild_id = chosen
            self.answers["discord_server_id"] = guild_id
            self.save()

            # Select / create channels
            try:
                chan_list = discord_conn.channels(token, guild_id)
            except ConnectorError as exc:
                print(_red(f"  Could not list channels: {exc}"))
                chan_list = []

            for key, ch_name, optional in (
                ("channel_general", "general", False),
                ("channel_signals", "signals", False),
                ("channel_staff", "staff", True),
            ):
                label = f"Choose the #{ch_name} channel" + (" (optional)" if optional else "") + ":"
                cnav, cid = self._pick_from_list(
                    label,
                    chan_list,
                    allow_create="" if optional else ch_name,
                    optional=optional,
                )
                if cnav == NAV_BACK:
                    return NAV_BACK
                if cnav == "create":
                    try:
                        created = discord_conn.create_channel(token, guild_id, ch_name)
                        cid = created["id"]
                        chan_list.append(created)
                        print(_green(f"  Created #{created['name']}."))
                    except ConnectorError as exc:
                        print(_red(f"  Could not create #{ch_name}: {exc}"))
                        field = schema.field_by_key(key)
                        assert field is not None
                        _, cid = prompt_field(field, self.answers)
                self.answers[key] = cid
                self.save()

            # Owner confirmation
            try:
                owner = discord_conn.guild_owner(token, guild_id)
                print()
                if _prompt_yes_no(f"  Server owner is {owner['name']}. Is this you?", default=True):
                    self.answers["owner_discord_id"] = owner["id"]
                else:
                    owner_field = schema.field_by_key("owner_discord_id")
                    assert owner_field is not None
                    onav, oid = prompt_field(owner_field, self.answers)
                    if onav == NAV_BACK:
                        return NAV_BACK
                    self.answers["owner_discord_id"] = oid
            except ConnectorError:
                owner_field = schema.field_by_key("owner_discord_id")
                assert owner_field is not None
                onav, oid = prompt_field(owner_field, self.answers)
                if onav == NAV_BACK:
                    return NAV_BACK
                self.answers["owner_discord_id"] = oid
            self.save()

            outcome = self._run_check_prompt(section)
            if outcome == "fix":
                continue
            return NAV_NEXT

    def _run_google_signin(self) -> None:
        client_id = self.answers.get("google_client_id", "")
        client_secret = self.answers.get("google_client_secret", "")
        if not client_id or not client_secret:
            return
        write = self.answers.get("calendar_write", "false") == "true"
        print()
        if not _prompt_yes_no("  Sign in with Google now?", default=True):
            return
        verifier, challenge = google_conn.pkce_pair()
        state = os.urandom(18).hex()
        url = google_conn.auth_url(client_id, state, challenge, write=write)
        print()
        _print_wrapped("Open this link in your browser to sign in with Google:", indent="  ")
        print(f"    {url}")
        _print_wrapped(
            f"Waiting on {google_conn.CALLBACK_HOST}:{google_conn.CALLBACK_PORT} "
            "for the browser to return...",
            indent="  ",
        )
        try:
            code = google_conn.wait_for_callback(state)
            refresh = google_conn.exchange_code(client_id, client_secret, code, verifier)
        except ConnectorError as exc:
            print(_red(f"  Google sign-in failed: {exc}"))
            return
        self.answers["google_refresh_token"] = refresh
        self.save()
        print(_green("  Google sign-in saved."))

    def _run_field_list(self, fields: list[schema.Field], *, optional_section: bool) -> str:
        idx = 0
        while idx < len(fields):
            field = fields[idx]
            if not schema.is_visible(field, self.answers):
                idx += 1
                continue
            # Special Google sign-in right after client ID + secret are entered.
            if field.key == "google_refresh_token":
                if self.answers.get("google_client_id") and self.answers.get("google_client_secret"):
                    self._run_google_signin()
                    if self.answers.get("google_refresh_token"):
                        idx += 1
                        continue
                idx += 1
                continue
            nav, val = prompt_field(field, self.answers, optional_section=optional_section)
            if nav == NAV_SKIP:
                return NAV_SKIP
            if nav == NAV_BACK:
                # Step back to previous visible field
                prev = idx - 1
                while prev >= 0 and not schema.is_visible(fields[prev], self.answers):
                    prev -= 1
                if prev < 0:
                    return NAV_BACK
                idx = prev
                continue
            self.answers[field.key] = val
            self.save()
            idx += 1
        return NAV_NEXT

    def run_section(self, section: schema.Section) -> str:
        """Run one section. Skipping an optional one leaves it as it was before."""
        before = {f.key: self.answers.get(f.key, "") for f in section.fields}
        check_before = self.check_results.get(section.id)
        nav = self._run_section(section)
        if nav != NAV_SKIP:
            self.skipped_optional.discard(section.id)
            return nav
        self.answers.update(before)
        self.check_results.pop(section.id, None)
        if check_before:
            self.check_results[section.id] = check_before
        self.skipped_optional.add(section.id)
        self.save()
        print(_dim(f"  Skipped {section.title}."))
        return nav

    def _is_off(self, section: schema.Section) -> bool:
        """True when an optional section has nothing to check."""
        switch = {"mail": "mail_provider", "calendar": "calendar_mode"}.get(section.id)
        if switch:
            return (self.answers.get(switch) or "none") == "none"
        return not any(self.answers.get(f.key) for f in section.fields if schema.is_secret(f) or f.type == "url")

    def _run_section(self, section: schema.Section) -> str:
        if section.id == "claude":
            return self.run_claude_section(section)
        if section.id == "discord":
            return self.run_discord_section(section)

        while True:
            print()
            _rule(section.title)
            _print_wrapped(section.intro)
            if section.optional:
                _print_wrapped("Enter 's' at any prompt to skip this section.", indent="  ")

            normal_fields = [f for f in section.fields if not f.advanced]
            nav = self._run_field_list(normal_fields, optional_section=section.optional)
            if nav == NAV_BACK:
                return NAV_BACK
            if nav == NAV_SKIP:
                return NAV_SKIP

            advanced_fields = [
                f for f in section.fields if f.advanced and schema.is_visible(f, self.answers)
            ]
            if advanced_fields:
                print()
                if _prompt_yes_no(f"  Configure advanced {section.title.lower()} settings?", default=False):
                    anav = self._run_field_list(advanced_fields, optional_section=section.optional)
                    if anav == NAV_SKIP:
                        return NAV_SKIP

            self.check_results.pop(section.id, None)
            if section.check and not self._is_off(section):
                outcome = self._run_check_prompt(section)
                if outcome == "fix":
                    continue
                if outcome == "skip":
                    return NAV_SKIP
            return NAV_NEXT

    def _section_status(self, section: schema.Section) -> str:
        if section.id in self.check_results:
            return "connected" if self.check_results[section.id].ok else "check failed"
        for f in section.fields:
            val = self.answers.get(f.key, "")
            if val and val != f.default and schema.is_visible(f, self.answers):
                return "set, not checked" if section.check else "set"
        return "skipped" if section.id in self.skipped_optional else "not set"

    def run_optional_menu(self) -> str:
        optional = [s for s in schema.SECTIONS if s.optional]
        while True:
            print()
            _rule("Optional sections")
            _print_wrapped("Choose a section to configure, or press Enter when you are done.")
            print()
            for idx, sec in enumerate(optional, 1):
                state = self._section_status(sec)
                print(f"  {idx}) {sec.title}: {state}")
            print()
            raw = input("  Section number, 'd' for review, or 'b' to go back: ").strip().lower()
            if raw in ("", "d", "done"):
                return NAV_NEXT
            if raw == "b":
                return NAV_BACK
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(optional):
                    self.run_section(optional[idx - 1])
                    continue
            print(_red(f"  Enter 1-{len(optional)}, 'd', or 'b'."))

    def print_review(self) -> None:
        print()
        _rule("Review settings")
        for idx, sec in enumerate(schema.SECTIONS, 1):
            print()
            print(_bold(f"{idx}. {sec.title}"))
            for f in sec.fields:
                if not schema.is_visible(f, self.answers):
                    continue
                val = self.answers.get(f.key, "")
                if f.advanced and (not val or val == f.default):
                    continue
                shown = _format_current(f, val)
                if schema.is_secret(f):
                    shown = "set" if val else "not set"
                _print_wrapped(f"{f.label}: {shown}", indent="  ")

    def run_review(self, *, answers_only: Path | None) -> str:
        all_sections = list(schema.SECTIONS)
        while True:
            self.print_review()
            print()
            action_word = f"write {answers_only}" if answers_only else "install Karakos"
            raw = input(
                f"  Enter to {action_word}, section number to edit, or 'b' back: "
            ).strip().lower()
            if raw in ("", "i", "install", "y", "yes"):
                problems = _problems(self.answers)
                if not problems:
                    return NAV_NEXT
                print()
                print(_red("  Some answers are missing or not right yet:"))
                for section_title, problem in problems:
                    _print_wrapped(f"- {section_title}: {problem}", indent="  ", subsequent_indent="    ")
                input("  Press Enter to see the sections again: ")
                continue
            if raw == "b":
                return NAV_BACK
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(all_sections):
                    self.run_section(all_sections[idx - 1])
                    continue
            print(_red("  Press Enter to continue, enter a section number, or 'b'."))


def _build_output_answers(draft: dict) -> dict:
    """Return a clean dict containing only schema-known keys."""
    out = {}
    for f in schema.iter_fields():
        val = draft.get(f.key, "")
        if val != "":
            out[f.key] = val
        elif f.default != "" and not f.required and f.key != "primary_agent_name":
            out[f.key] = f.default
    return out


def _problems(draft: dict) -> list[tuple[str, str]]:
    """What setup.sh would refuse, as (section title, plain sentence)."""
    values, errors = setup_answers.resolve(_build_output_answers(draft), {})
    if not errors:
        errors = setup_answers.validate(values)
    found = []
    for err in errors:
        key = re.search(r"'([a-z0-9_]+)'", err)
        title = next((s.title for s in schema.SECTIONS for f in s.fields if key and f.key == key.group(1)), "Settings")
        found.append((title, _plain_error(err)))
    return found


def _setup_service(action: str) -> None:
    """The browser wizard uses the same port and the same saved answers, so only
    one of the two may run. Without the service this does nothing."""
    unit = Path.home() / ".config" / "systemd" / "user" / "karakos-setup.service"
    if unit.is_file() and shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", action, "karakos-setup.service"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


@contextlib.contextmanager
def _browser_wizard_paused():
    _setup_service("stop")
    try:
        yield
    finally:
        # After a finished setup the unit's own condition keeps it off.
        _setup_service("start")


def _run_install(answers: dict, state_path: Path) -> int:
    fd, tmp_name = tempfile.mkstemp(prefix="karakos-answers-", suffix=".json")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        save_json_0600(tmp_path, answers)
        print()
        _rule("Installing Karakos")
        cmd = [str(ROOT / "setup.sh"), "--native", "--answers", str(tmp_path)]
        rc = subprocess.run(cmd, cwd=str(ROOT)).returncode
        if rc == 0:
            try:
                state_path.unlink()
            except OSError:
                pass
            print(_green("Karakos setup finished."))
        else:
            print(_red(f"Setup exited with code {rc}. Your progress is kept at {state_path}."))
        return rc
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interactive Karakos setup wizard.")
    parser.add_argument(
        "--answers-only",
        metavar="FILE",
        help="Write the answers JSON file (mode 0600) and stop without installing.",
    )
    args = parser.parse_args(argv)
    answers_only = Path(args.answers_only) if args.answers_only else None

    with _browser_wizard_paused():
        return _run_wizard(answers_only)


def _run_wizard(answers_only: Path | None) -> int:
    state_path = progress_path()
    answers = load_progress(state_path)
    if answers:
        print()
        _print_wrapped(f"Found saved progress at {state_path}.")
        try:
            if not _prompt_yes_no("Resume where you left off?", default=True):
                answers = {}
        except (KeyboardInterrupt, EOFError):
            print()
            return 130

    wizard = Wizard(answers, state_path)
    required_sections = [s for s in schema.SECTIONS if not s.optional]

    try:
        wizard.run_welcome()
        step = "required"
        req_idx = 0
        while True:
            if step == "required":
                if req_idx >= len(required_sections):
                    step = "optional"
                    continue
                nav = wizard.run_section(required_sections[req_idx])
                if nav == NAV_BACK:
                    req_idx = max(0, req_idx - 1)
                else:
                    req_idx += 1
            elif step == "optional":
                nav = wizard.run_optional_menu()
                if nav == NAV_BACK:
                    req_idx = len(required_sections) - 1
                    step = "required"
                else:
                    step = "review"
            elif step == "review":
                nav = wizard.run_review(answers_only=answers_only)
                if nav == NAV_BACK:
                    step = "optional"
                    continue
                break

        final_answers = _build_output_answers(wizard.answers)
        if answers_only is not None:
            save_json_0600(answers_only, final_answers)
            print(_green(f"Wrote answers to {answers_only}."))
            return 0
        return _run_install(final_answers, state_path)
    except (KeyboardInterrupt, EOFError):
        wizard.save()
        print()
        _print_wrapped(
            f"Stopped. Your progress was saved to {state_path}. "
            "Run this wizard again to resume."
        )
        return 130


if __name__ == "__main__":
    sys.exit(main())
