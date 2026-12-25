"""household.py — the one read interface over household facts that core/ code needs.

Each fact has one home; this module reads them all, so core code never names a
household person, id, number or place:

  principals, Discord ids, phones, emails, Discord usernames
      data/household-identity.json (also read by lib/principals.py)
  channel ids
      config/channels.json
  places, home included
      data/contacts.json ("places")
  facts with no other home
      config/household.json

Every loader returns {} when its file is missing, so a public checkout imports
cleanly. Files are read per call (no import-time cache), so tests can point
HOUSEHOLD_IDENTITY_PATH and KARAKOS_HOME at a temp tree.

Exposes:
    member(account) -> dict            the members entry whose "account" equals account
    discord_id(account) -> str         that member's Discord id (the members key)
    mention(account) -> str            "<@id>" for that member
    channel_id(name) -> str            config/channels.json channels[name]["id"]
    name(account) -> str               first word of that member's display name
    principal_accounts() -> list[str]  account names of "owner" members, in order
    get(dotted, default=None)          dotted lookup into config/household.json
    lint_literals() -> list[str]       sorted unique household literals for the
                                       core-coupling lint (rule R5)

member(), discord_id(), name() and channel_id() raise KeyError when the entry is absent.

CLI (shell callers; prints the value, exit 0; exit 2 on a missing key or bad usage):
    household.py discord-id <account>
    household.py mention <account>
    household.py name <account>
    household.py owner-account <index>
    household.py phone <account>
    household.py email <account>
    household.py channel-id <name>
    household.py get <dotted.key>
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402


def _load(path: Path) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _identity_path() -> Path:
    return Path(os.environ.get("HOUSEHOLD_IDENTITY_PATH")
                or str(_paths.data() / "household-identity.json"))


def _members() -> dict:
    return _load(_identity_path()).get("members") or {}


def _channels() -> dict:
    return _load(_paths.config() / "channels.json").get("channels") or {}


def _overlay() -> dict:
    return _load(_paths.config() / "household.json")


def _find(account: str) -> tuple[str, dict]:
    for key, entry in _members().items():
        if isinstance(entry, dict) and entry.get("account") == account:
            return key, entry
    raise KeyError(account)


def member(account: str) -> dict:
    """The members entry (a copy) whose account equals account; KeyError if none."""
    return dict(_find(account)[1])


def discord_id(account: str) -> str:
    """The Discord id of the member with this account; KeyError if none."""
    return _find(account)[0]


def mention(account: str) -> str:
    """Discord mention for the member with this account; KeyError if none."""
    return f"<@{discord_id(account)}>"


def name(account: str) -> str:
    """First word of the member's display name (First Last -> First); KeyError if none."""
    words = str(member(account).get("display") or "").split()
    return words[0] if words else ""


def principal_accounts() -> list[str]:
    """Account names of members whose roles include "owner", in file order."""
    return [
        str(entry["account"])
        for entry in _members().values()
        if isinstance(entry, dict)
        and "owner" in (entry.get("roles") or [])
        and entry.get("account")
    ]


def channel_id(name: str) -> str:
    """Discord channel id for a channel name in config/channels.json; KeyError if absent."""
    return _channels()[name]["id"]


def get(dotted: str, default: Any = None) -> Any:
    """Dotted lookup into config/household.json: get("section.key.name")."""
    node: Any = _overlay()
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def lint_literals() -> list[str]:
    """Sorted unique household literals: every member's Discord id, phone, email,
    Discord username and display first word, plus lint_extra_literals from
    config/household.json. Empty values are skipped; [] when both files are missing."""
    found: set[str] = set()
    for key, entry in _members().items():
        if not isinstance(entry, dict):
            continue
        values = [key, entry.get("phone"), entry.get("email"), entry.get("discord_username")]
        words = str(entry.get("display") or "").split()
        if words:
            values.append(words[0])
        found.update(str(v).strip() for v in values if v)
    extra = _overlay().get("lint_extra_literals") or []
    if isinstance(extra, list):
        found.update(str(v).strip() for v in extra if v)
    found.discard("")
    return sorted(found)


_USAGE = ("usage: household.py discord-id|mention|name|phone|email <account> | "
          "owner-account <index> | channel-id <name> | get <dotted.key>")


def _lookup(cmd: str, arg: str) -> Any:
    if cmd == "discord-id":
        return discord_id(arg)
    if cmd == "mention":
        return mention(arg)
    if cmd == "name":
        return name(arg)
    if cmd == "owner-account":
        try:
            idx = int(arg)
        except ValueError as exc:
            raise ValueError(cmd) from exc
        accounts = principal_accounts()
        if idx < 0 or idx >= len(accounts):
            raise KeyError(arg)
        return accounts[idx]
    if cmd in ("phone", "email"):
        return member(arg)[cmd]
    if cmd == "channel-id":
        return channel_id(arg)
    if cmd == "get":
        value = get(arg)
        if value is None:
            raise KeyError(arg)
        return value
    raise ValueError(cmd)


def main(argv: list[str] | None = None) -> int:
    """Shell entry point: print one household value; 2 on a missing key or bad usage."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(_USAGE, file=sys.stderr)
        return 2
    cmd, arg = args
    try:
        value = _lookup(cmd, arg)
    except ValueError:
        print(_USAGE, file=sys.stderr)
        return 2
    except KeyError:
        print(f"household: no {cmd} for {arg}", file=sys.stderr)
        return 2
    print(value if isinstance(value, str) else json.dumps(value))
    return 0


if __name__ == "__main__":
    sys.exit(main())
