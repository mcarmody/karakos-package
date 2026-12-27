#!/usr/bin/env python3
"""Answers file for ``./setup.sh --answers <file.json>`` (unattended install).

Reads every field defined in ``lib/settings_schema.py``, resolves secrets named
by environment variable, applies schema defaults and validation rules, and
reports *every* problem at once. Prints the normalised answers as JSON for
``setup.sh`` and ``lib/setup_env.py`` to consume.

    python3 lib/setup_answers.py answers.json          # JSON on stdout, exit 0
                                                       # problems on stderr, exit 2

Any field may be given literally (``"discord_bot_token": "..."``) or by the
name of an environment variable (``"discord_bot_token_env": "DISCORD_BOT_TOKEN"``).
Literal wins when both are present. Unknown keys are an error, so a typo does
not silently fall back to a default.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import available_timezones

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry  # noqa: E402  (slugify_id and the reserved monitor ids live there)
import settings_schema as schema  # noqa: E402

_ALL_FIELDS = schema.iter_all_fields()
_FIELD_MAP = {f.key: f for f in _ALL_FIELDS}

# Derived from lib/settings_schema.py. Kept under the existing module-level names.
FIELDS = {
    f.key: (f.required, None if (f.required or f.key == "primary_agent_name") else f.default)
    for f in _ALL_FIELDS
}
SECRET_FIELDS = {f.key for f in _ALL_FIELDS if schema.is_secret(f)}
SNOWFLAKES = tuple(f.key for f in _ALL_FIELDS if f.type == "snowflake")
MONEY = tuple(f.key for f in _ALL_FIELDS if f.type == "money")
FREE_TEXT_FIELDS = frozenset({"household_members", "about_extra", "assistant_character"})

_PORT_FIELDS = {"mail_imap_port", "mail_smtp_port", "dashboard_port", "agent_server_port"}
_FRACTION_FIELDS = {"cost_warning_threshold"}
_NON_NEGATIVE_FLOAT_FIELDS = {"memory_decay_rate"}
_NON_NEGATIVE_INT_FIELDS = {"outage_alert_after_s", "memory_max_episodes"}
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_NO_NL_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")
_AGENT_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_VALID_VOICES = frozenset(v for v, _ in schema.VOICE_CHOICES)


def slugify_agent_name(name: str) -> str:
    """Convert a typed agent name (e.g. 'Ledger') to an id ('ledger').

    Returns '' when nothing valid remains (never falls back to 'karakos').
    """
    raw = str(name or "").strip().lower()
    if not raw:
        return ""
    slug = re.sub(r"[^a-z0-9-]+", "-", raw)
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug or not slug[0].isalpha():
        return ""
    slug = slug[:32].rstrip("-")
    return slug if _AGENT_SLUG_RE.match(slug) else ""


def parse_extra_agents(raw) -> tuple[list[dict] | None, str | None]:
    """Parse ``extra_agents`` from a list or JSON string. -> (items, error)."""
    if raw in (None, "", []):
        return [], None
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            return None, "'extra_agents' must be a JSON list of agents"
    else:
        data = raw
    if not isinstance(data, list):
        return None, "'extra_agents' must be a list"
    return data, None

_TIMEZONES: frozenset[str] | None = None


def _timezones() -> frozenset[str]:
    global _TIMEZONES
    if _TIMEZONES is None:
        _TIMEZONES = frozenset(available_timezones())
    return _TIMEZONES


def _env_key(field):
    return f"{field}_env"


def _fmt_val(field, value):
    """Return a printable representation of ``value`` without leaking secrets."""
    if field in SECRET_FIELDS:
        return "[redacted]"
    return repr(value)


def resolve(raw, env):
    """-> (values, errors). Fills defaults; does not validate formats."""
    errors, values = [], {}
    if not isinstance(raw, dict):
        return {}, ["the answers file must be a JSON object"]
    known = set(FIELDS) | {_env_key(f) for f in FIELDS}
    for key in sorted(set(raw) - known):
        if key.startswith("_"):      # "_comment" style keys are allowed
            continue
        errors.append(f"unknown field '{key}'")
    for field, (required, default) in FIELDS.items():
        fdef = _FIELD_MAP[field]
        literal, ref = raw.get(field), raw.get(_env_key(field))
        value = None
        if literal not in (None, ""):
            if fdef.type == "chips" and isinstance(literal, list):
                if not all(isinstance(x, str) for x in literal):
                    errors.append(f"'{field}' must be a list of strings")
                    continue
                value = "\n".join(x.strip() for x in literal if x.strip())
            elif fdef.type == "agents":
                items, err = parse_extra_agents(literal)
                if err:
                    errors.append(err)
                    continue
                value = json.dumps(items) if items else ""
            elif isinstance(literal, bool):
                if fdef.type == "bool":
                    value = "true" if literal else "false"
                else:
                    errors.append(f"'{field}' must be a string or number")
                    continue
            elif not isinstance(literal, (str, int, float)):
                errors.append(f"'{field}' must be a string or number")
                continue
            else:
                value = str(literal)
        elif ref not in (None, ""):
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ref):
                errors.append(f"'{_env_key(field)}' must be an environment variable name")
                continue
            value = env.get(ref)
            if value in (None, ""):
                errors.append(f"'{field}': environment variable {ref} is not set")
                continue
        if value is None:
            if required:
                errors.append(
                    f"missing required field '{field}'"
                    + (f" (or '{_env_key(field)}')" if field in SECRET_FIELDS else "")
                )
                continue
            value = default
            # ./setup.sh writes DASHBOARD_BIND from this variable; an answers
            # file that says nothing must not take it back.
            if field == "dashboard_lan" and env.get("KARAKOS_DASHBOARD_BIND") == "0.0.0.0":
                value = "true"
        if value is None:
            values[field] = None
        elif fdef.type == "multiline":
            # Keep newlines between items; trim outer blank lines only.
            values[field] = str(value).strip("\n")
        else:
            values[field] = str(value).strip()
    return values, errors


def _validate_url(value):
    parsed = urlsplit(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and not any(c.isspace() for c in value)


def _validate_email(value):
    if any(c.isspace() for c in value):
        return False
    if value.count("@") != 1:
        return False
    local, domain = value.split("@", 1)
    return bool(local) and bool(domain) and "." in domain and not domain.startswith(".") and not domain.endswith(".")


def _validate_float_range(value, lo, hi, inclusive_hi=True):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(num):
        return False
    if num < lo:
        return False
    return num <= hi if inclusive_hi else num < hi


def validate(values):
    """Format, conditional and agent-name rules. Returns a list of problems."""
    errors = []

    for field, value in values.items():
        if value is None or value == "":
            continue
        fdef = _FIELD_MAP.get(field)
        if fdef is not None and not schema.is_visible(fdef, values):
            # Hidden fields (show_if not met) are never required or validated.
            continue
        if fdef is not None and fdef.type == "agents":
            items, err = parse_extra_agents(value)
            if err:
                errors.append(err)
                continue
            seen_slugs: set[str] = set()
            primary_id = registry.slugify_id(values.get("primary_agent_name") or values.get("system_name") or "")
            monitor_id = registry.slugify_id(values.get("monitor_agent_name") or "monitor")
            if values.get("primary_agent_name") or values.get("system_name"):
                seen_slugs.add(primary_id)
            seen_slugs.add(monitor_id)
            for idx, item in enumerate(items, 1):
                if not isinstance(item, dict):
                    errors.append(f"'extra_agents' item {idx} must be an object")
                    continue
                name = str(item.get("name", "")).strip()
                if not name:
                    errors.append(f"'extra_agents' item {idx} needs a name")
                    continue
                if _CTRL_RE.search(name):
                    errors.append(f"'extra_agents' item {idx} name contains a control character")
                    continue
                slug = slugify_agent_name(name)
                if not slug:
                    errors.append(f"'extra_agents' item {idx} name {name!r} leaves nothing usable after conversion")
                    continue
                if slug in registry.RESERVED_MONITOR_IDS:
                    errors.append(f"'extra_agents' item {idx} name {name!r} is reserved")
                    continue
                if slug in seen_slugs:
                    errors.append(f"'extra_agents' item {idx} name {name!r} is a duplicate ({slug})")
                    continue
                seen_slugs.add(slug)
                job = str(item.get("job", "")).replace("\r\n", "\n").strip()
                if not job:
                    errors.append(f"'extra_agents' item {idx} ({name}) needs a job")
                    continue
                if _CTRL_NO_NL_RE.search(job):
                    errors.append(f"'extra_agents' item {idx} ({name}) job contains a control character")
                    continue
                if len(job) > schema.FREE_TEXT_MAX:
                    errors.append(f"'extra_agents' item {idx} ({name}) job is too long (max {schema.FREE_TEXT_MAX} characters)")
                    continue
                voice = str(item.get("voice", "")).strip().lower()
                if voice and voice not in _VALID_VOICES:
                    opts = ", ".join(sorted(_VALID_VOICES))
                    errors.append(f"'extra_agents' item {idx} ({name}) voice must be one of {opts} or empty")
            continue

        if fdef is not None and fdef.type == "chips":
            if _CTRL_NO_NL_RE.search(value):
                errors.append(f"'{field}' contains a control character")
                continue
            allowed = {v for v, _ in fdef.choices}
            for item in [ln.strip() for ln in value.replace("|", "\n").split("\n") if ln.strip()]:
                if allowed and item not in allowed:
                    errors.append(f"'{field}' contains unknown topic {_fmt_val(field, item)}")
            continue

        if fdef is not None and fdef.type == "multiline":
            if _CTRL_NO_NL_RE.search(value):
                errors.append(f"'{field}' contains a control character")
                continue
            if field in FREE_TEXT_FIELDS and len(value) > schema.FREE_TEXT_MAX:
                errors.append(f"'{field}' must be at most {schema.FREE_TEXT_MAX} characters")
                continue
            if field not in FREE_TEXT_FIELDS:
                for i, line in enumerate(value.split("\n"), 1):
                    if "|" in line:
                        errors.append(f"'{field}' item {i} contains '|' which cannot be stored in .env")
                    elif _CTRL_RE.search(line):
                        errors.append(f"'{field}' item {i} contains a control character")
        else:
            if _CTRL_RE.search(value):
                errors.append(f"'{field}' contains a control character or newline")
                continue

        if fdef is None:
            continue

        if fdef.type == "choice":
            allowed = {v for v, _ in fdef.choices}
            if value not in allowed:
                opts = ", ".join(v for v, _ in fdef.choices)
                errors.append(f"'{field}' must be one of {opts}, got {_fmt_val(field, value)}")
        elif fdef.type == "bool":
            if value not in ("true", "false"):
                errors.append(f"'{field}' must be 'true' or 'false', got {_fmt_val(field, value)}")
        elif fdef.type == "int":
            if not re.fullmatch(r"\d+", value):
                errors.append(f"'{field}' must be an integer, got {_fmt_val(field, value)}")
            else:
                num = int(value)
                if field in _PORT_FIELDS and not (1 <= num <= 65535):
                    errors.append(f"'{field}' must be a port from 1 to 65535, got {num}")
                elif field in _NON_NEGATIVE_INT_FIELDS and num < 0:
                    errors.append(f"'{field}' must be 0 or greater, got {num}")
                elif field not in _PORT_FIELDS and field not in _NON_NEGATIVE_INT_FIELDS and num < 1:
                    errors.append(f"'{field}' must be at least 1, got {num}")
        elif fdef.type == "url":
            if not _validate_url(value):
                errors.append(f"'{field}' must be an http or https URL, got {_fmt_val(field, value)}")
        elif fdef.type == "email":
            if not _validate_email(value):
                errors.append(f"'{field}' must be a valid email address, got {_fmt_val(field, value)}")
        elif fdef.type == "timezone":
            if value not in _timezones():
                errors.append(f"'{field}' is not a recognised IANA time zone, got {_fmt_val(field, value)}")
        elif field in _FRACTION_FIELDS:
            if not _validate_float_range(value, 0.0, 1.0):
                errors.append(f"'{field}' must be a number between 0 and 1, got {_fmt_val(field, value)}")
        elif field in _NON_NEGATIVE_FLOAT_FIELDS:
            if not _validate_float_range(value, 0.0, float("inf"), inclusive_hi=False):
                errors.append(f"'{field}' must be a non-negative number, got {_fmt_val(field, value)}")

    for field in SNOWFLAKES:
        v = values.get(field)
        if v and not re.fullmatch(r"\d{15,25}", v):
            errors.append(f"'{field}' must be a Discord ID (15 to 25 digits), got {v!r}")

    money_ok = True
    for field in MONEY:
        v = values.get(field)
        try:
            ok = v is not None and re.fullmatch(r"\d+(\.\d+)?", v) is not None and float(v) > 0
        except ValueError:
            ok = False
        if not ok:
            money_ok = False
            errors.append(f"'{field}' must be a positive number of USD, got {v!r}")
    if money_ok and values.get("cost_daily_limit") and values.get("cost_monthly_limit"):
        if float(values["cost_daily_limit"]) > float(values["cost_monthly_limit"]):
            errors.append("'cost_daily_limit' is larger than 'cost_monthly_limit'")

    # Conditional rules
    mail_provider = values.get("mail_provider") or "none"
    if mail_provider != "none":
        for req in ("mail_address", "mail_password"):
            if not values.get(req):
                errors.append(f"'{req}' is required when mail_provider is '{mail_provider}'")
        if mail_provider == "other":
            for req in ("mail_imap_host", "mail_smtp_host"):
                if not values.get(req):
                    errors.append(f"'{req}' is required when mail_provider is 'other'")

    calendar_mode = values.get("calendar_mode") or "none"
    if calendar_mode == "link":
        links = [ln.strip() for ln in (values.get("calendar_links") or "").split("\n") if ln.strip()]
        if not links:
            errors.append("'calendar_links' is required when calendar_mode is 'link'")
    elif calendar_mode == "caldav":
        for req in ("caldav_url", "caldav_user", "caldav_password"):
            if not values.get(req):
                errors.append(f"'{req}' is required when calendar_mode is 'caldav'")
    elif calendar_mode == "google":
        for req in ("google_client_id", "google_client_secret", "google_refresh_token"):
            if not values.get(req):
                errors.append(f"'{req}' is required when calendar_mode is 'google'")

    ha_url = values.get("ha_url") or ""
    ha_token = values.get("ha_token") or ""
    if bool(ha_url) != bool(ha_token):
        missing = "ha_token" if ha_url else "ha_url"
        present = "ha_url" if ha_url else "ha_token"
        errors.append(f"'{missing}' is required when '{present}' is set")

    # Same rules as the wizard: ids are slugs; the monitor may not name a system
    # component or equal the primary.
    primary = values.get("primary_agent_name") or values.get("system_name")
    monitor = values.get("monitor_agent_name")
    if primary and monitor:
        pid, mid = registry.slugify_id(primary), registry.slugify_id(monitor)
        if mid in registry.RESERVED_MONITOR_IDS:
            errors.append(
                f"'monitor_agent_name' {monitor!r} is reserved (names a system "
                f"component); choose another"
            )
        elif mid == pid:
            errors.append("'monitor_agent_name' must differ from the primary agent's name")
    return errors


def load(path, env=None):
    """Read, resolve and validate. -> (answers, errors); answers is {} on error."""
    env = os.environ if env is None else env
    try:
        raw = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {}, [f"answers file not found: {path}"]
    except (OSError, ValueError) as exc:
        return {}, [f"cannot read {path} as JSON: {exc}"]
    values, errors = resolve(raw, env)
    errors += validate(values)
    if errors:
        return {}, errors
    if not values.get("primary_agent_name"):
        values["primary_agent_name"] = values["system_name"]
    return values, []


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 2
    answers, errors = load(argv[0])
    if errors:
        print(f"{argv[0]}: {len(errors)} problem(s):", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    json.dump(answers, sys.stdout)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
