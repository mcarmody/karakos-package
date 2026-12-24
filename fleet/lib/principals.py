"""principals.py — household identity: owner principals AND Discord id -> account.

Two halves, one module (ANDURIL consolidation 2026-09-30; lib/household_identity.py
is now an alias shim that resolves to this very module object):

  1. Principals: the set of household "owner" accounts with full authority.
  2. Attribution: Discord user id -> canonical household account (see the
     "Attribution" section below: account_for / member_for / attribute /
     is_household).

The two halves keep their own registry-path attributes on purpose, because
their semantics differ and tests patch them independently:
  IDENTITY_PATH  (principals; workspace-relative, read once at import)
  REGISTRY_PATH  (attribution; $HOUSEHOLD_IDENTITY_PATH override, re-read per call)

--- Principals ---

Every principal is a fully permitted admin with full parity and authority. Any
code that gated a feature on one principal's Discord id, phone number, or name alone
was gating on "the one human who can authorize this"; that set can have several
members, both read from `data/household-identity.json` rather than
hard-coded, so a future third principal is a data change, not a code change.

A member is a principal iff "owner" appears in their `roles` list in
household-identity.json. As of 2026-09-26 that is the principal and the second principal.

Exposes:
    PRINCIPAL_DISCORD_IDS      set[str]  — Discord user ids, as strings
    PRINCIPAL_DISCORD_IDS_INT  set[int]  — same, as ints (Discord ids are
                                           passed as both types across the
                                           codebase; keep both to avoid a
                                           str(x) == y / x == int(y) footgun
                                           at every call site)
    PRINCIPAL_PHONES           set[str]  — E.164 phone numbers
    PRINCIPAL_NAMES            set[str]  — lowercased names/usernames/accounts
                                           (display name, discord_username,
                                           account key, and "first last" if
                                           display has a space)

    principal_discord_ids() -> list[str] — ids of every principal, in order
    is_principal(x)   -> bool          — accepts an int/str Discord id, a
                                          phone string, or a name (any case)
    principal_for(x)  -> dict | None   — the member dict (from
                                          household-identity.json, plus its
                                          "id" key set to the Discord id) for
                                          whichever identifier matched, or
                                          None
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = _paths.home()
IDENTITY_PATH = _paths.data() / "household-identity.json"


def _load_members() -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(IDENTITY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw.get("members", {}) or {}


def _is_owner(member: dict[str, Any]) -> bool:
    return "owner" in (member.get("roles") or [])


def _build() -> tuple[dict[str, dict[str, Any]], set[str], set[int], set[str], set[str]]:
    members = _load_members()
    by_id: dict[str, dict[str, Any]] = {}
    ids: set[str] = set()
    ids_int: set[int] = set()
    phones: set[str] = set()
    names: set[str] = set()
    for discord_id, member in members.items():
        if not _is_owner(member):
            continue
        entry = {**member, "id": discord_id}
        by_id[discord_id] = entry
        ids.add(discord_id)
        try:
            ids_int.add(int(discord_id))
        except (TypeError, ValueError):
            pass
        phone = member.get("phone")
        if phone:
            phones.add(phone)
        for key in ("display", "discord_username", "account"):
            val = member.get(key)
            if val:
                names.add(str(val).strip().lower())
        display = member.get("display")
        if display and " " in display:
            names.add(display.strip().lower())
    return by_id, ids, ids_int, phones, names


_BY_ID, PRINCIPAL_DISCORD_IDS, PRINCIPAL_DISCORD_IDS_INT, PRINCIPAL_PHONES, PRINCIPAL_NAMES = _build()


def principal_mention(x: Any) -> str:
    """Discord mention (`<@id>`) for the principal x identifies, or "" if none."""
    m = principal_for(x)
    return f"<@{m['id']}>" if m else ""


def principal_discord_ids() -> list[str]:
    """Discord ids of every principal, as strings, in household-identity order."""
    return list(_BY_ID)


def principal_mentions() -> str:
    """Space-joined mentions of every principal, in household-identity order."""
    return " ".join(f"<@{i}>" for i in _BY_ID)


def is_principal(x: Any) -> bool:
    """True if x identifies a principal: a Discord id (int or str), a phone
    number, or a name/username/account (case-insensitive)."""
    return principal_for(x) is not None


def principal_for(x: Any) -> dict[str, Any] | None:
    """The member dict for whichever principal x identifies, or None."""
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
    if s in _BY_ID:
        return _BY_ID[s]
    if s in PRINCIPAL_PHONES:
        for member in _BY_ID.values():
            if member.get("phone") == s:
                return member
    lowered = s.lower()
    if lowered in PRINCIPAL_NAMES:
        for member in _BY_ID.values():
            candidates = {str(member.get(k, "")).strip().lower() for k in
                          ("display", "discord_username", "account")}
            if member.get("display"):
                candidates.add(member["display"].strip().lower())
            if lowered in candidates:
                return member
    return None


# --- Attribution (formerly lib/household_identity.py) ---------------------
# Discord user ID -> canonical household account.
#
# Attribution used to come from `message.author.display_name`, which is the one
# piece of identity the member themselves controls — rename yourself and your
# pantry adds start landing under a different name, with no error anywhere. This
# maps the stable guild-scoped user ID to the dashboard account instead.
#
# `account_for()` returns None for anyone unregistered rather than falling back to
# a display name. A caller that wants the old behaviour has to ask for it, so a
# guess can never be mistaken for a lookup.

REGISTRY_PATH = Path(
    os.environ.get("HOUSEHOLD_IDENTITY_PATH")
    or str(_paths.data() / "household-identity.json")
)


def _load() -> dict:
    try:
        return json.loads(REGISTRY_PATH.read_text()).get("members", {}) or {}
    except (OSError, ValueError):
        # A missing or malformed registry must not take down a relay mid-message.
        return {}


def account_for(discord_user_id) -> Optional[str]:
    """Canonical account name for a Discord user ID, or None if unregistered."""
    return (_load().get(str(discord_user_id)) or {}).get("account")


def member_for(discord_user_id) -> Optional[dict]:
    """Full registry entry for a Discord user ID, or None if unregistered."""
    entry = _load().get(str(discord_user_id))
    return dict(entry) if entry else None


def attribute(discord_user_id, display_name=None, default=None) -> Optional[str]:
    """Best attribution for a Discord user, preferring the registry.

    Falls back to `display_name` only when explicitly given one — the fallback is
    the caller's decision to make, and it is visible at the call site.
    """
    return account_for(discord_user_id) or display_name or default


def is_household(discord_user_id) -> bool:
    """Whether this Discord user is a registered household member."""
    return "household" in ((_load().get(str(discord_user_id)) or {}).get("roles") or [])
