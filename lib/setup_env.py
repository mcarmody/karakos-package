#!/usr/bin/env python3
"""Write validated setup answers into ``config/.env``.

Replaces values in place where ``setup.sh`` already writes a line (for example
``TZ``, ``DASHBOARD_PORT``, ``AGENT_SERVER_PORT``, concurrency, memory and
retention settings), and appends any additional settings grouped under named
comment headers.

    python3 lib/setup_env.py ANSWERS.json --env config/.env
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings_schema as schema  # noqa: E402
import setup_answers as sa  # noqa: E402

_SAFE_UNQUOTED_RE = re.compile(r"^[A-Za-z0-9_./:@%+=,-]+$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")


def quote_env_value(value: str) -> str:
    """Quote ``value`` so bash ``. config/.env`` and systemd ``EnvironmentFile=``
    read the exact same string.

    - Safe ASCII values stay unquoted.
    - Values without ``'`` are wrapped in single quotes, which keep spaces,
      ``$``, ``#``, ``"`` and ``\\`` literal in both bash and systemd.
    - Values containing ``'`` are wrapped in double quotes with ``\\``, ``"``,
      ``$`` and `` ` `` escaped by a backslash, which both bash and systemd
      read back unchanged.
    """
    if _CTRL_RE.search(value):
        raise ValueError("value contains a control character or newline")
    if value == "":
        return ""
    if _SAFE_UNQUOTED_RE.match(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )
    return f'"{escaped}"'


def _format_field_value(field: schema.Field, raw: str) -> str:
    if field.key == "dashboard_lan":
        return "0.0.0.0" if raw == "true" else "127.0.0.1"
    if field.type == "multiline":
        items = [ln.strip() for ln in raw.split("\n") if ln.strip()]
        return "|".join(items)
    return raw


def build_env_groups(answers: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """Return ``[(section_title, [(ENV_NAME, value), ...]), ...]`` for visible
    schema fields that carry an ``env`` mapping."""
    groups: list[tuple[str, list[tuple[str, str]]]] = []
    for section in schema.SECTIONS:
        entries: list[tuple[str, str]] = []
        for field in section.fields:
            if not field.env:
                continue
            if not schema.is_visible(field, answers):
                continue
            raw = answers.get(field.key, "")
            if raw is None:
                continue
            val = _format_field_value(field, str(raw))
            if val == "" and field.key in ("timezone", "claude_oauth_token"):
                continue
            if val == "" and field.default == "":
                continue
            entries.append((field.env, val))
        if entries:
            groups.append((section.title, entries))
    # Preserve removed/legacy fields that carry an env mapping when present in answers.
    legacy_entries: list[tuple[str, str]] = []
    for field in schema.LEGACY_FIELDS:
        if not field.env:
            continue
        raw = answers.get(field.key, "")
        if raw is None:
            continue
        val = _format_field_value(field, str(raw))
        if val == "" and field.default == "":
            continue
        legacy_entries.append((field.env, val))
    if legacy_entries:
        groups.append(("Legacy settings", legacy_entries))
    return groups


def apply_env_text(existing_text: str, answers: dict) -> str:
    """Return updated ``.env`` contents with replacements in place and new
    settings appended in named comment groups."""
    groups = build_env_groups(answers)
    desired: dict[str, str] = {}
    for _, entries in groups:
        for key, val in entries:
            desired[key] = val

    lines = existing_text.splitlines(keepends=True) if existing_text else []
    replaced: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = _ASSIGN_RE.match(line)
        if m and m.group(1) in desired:
            key = m.group(1)
            replaced.add(key)
            ending = "\n" if line.endswith("\n") or not line else ""
            out.append(f"{key}={quote_env_value(desired[key])}{ending}")
        else:
            out.append(line)

    append_groups: list[tuple[str, list[tuple[str, str]]]] = []
    for title, entries in groups:
        missing = [(k, v) for k, v in entries if k not in replaced]
        if missing:
            append_groups.append((title, missing))

    if append_groups:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        for title, entries in append_groups:
            if out:
                out.append("\n")
            out.append(f"# {title}\n")
            for key, val in entries:
                out.append(f"{key}={quote_env_value(val)}\n")

    return "".join(out)


def write_env_file(env_path: Path, answers: dict) -> None:
    """Update ``env_path`` atomically with mode 0600."""
    existing = env_path.read_text() if env_path.exists() else ""
    new_text = apply_env_text(existing, answers)
    env_path.parent.mkdir(parents=True, exist_ok=True)
    old_umask = os.umask(0o077)
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=str(env_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(new_text)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, env_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    finally:
        os.umask(old_umask)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write validated answers into config/.env")
    ap.add_argument("answers", help="Path to answers JSON file")
    ap.add_argument("--env", dest="env_file", default="config/.env", help="Target .env file")
    args = ap.parse_args(argv)

    answers, errors = sa.load(args.answers)
    if errors:
        print(f"{args.answers}: {len(errors)} problem(s):", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    try:
        write_env_file(Path(args.env_file), answers)
    except ValueError as exc:
        print(f"cannot write {args.env_file}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
