#!/usr/bin/env python3
"""Generate docs/SETTINGS.md from lib/settings_schema.py.

Usage:
  python3 bin/gen-settings-doc.py          # write docs/SETTINGS.md
  python3 bin/gen-settings-doc.py --check  # exit 1 if docs/SETTINGS.md is stale
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "docs" / "SETTINGS.md"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.settings_schema import SECTIONS, Field, is_secret  # noqa: E402


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def _format_default(field: Field) -> str:
    if field.default == "":
        return ""
    return f"`{_md_cell(field.default)}`"


def _format_env(field: Field) -> str:
    if field.env == "":
        return "(placed by setup)"
    return f"`{field.env}`"


def _format_show_if(field: Field) -> str:
    if not field.show_if:
        return ""
    dep, expected = field.show_if
    if isinstance(expected, (tuple, list, set)):
        opts = ", ".join(str(x) for x in expected)
        return f"`{dep}` in ({opts})"
    return f"`{dep}` = `{expected}`"


def _format_notes(field: Field) -> str:
    parts: list[str] = []
    if is_secret(field):
        parts.append("Secret.")
    if field.advanced:
        parts.append("Advanced.")
    cond = _format_show_if(field)
    if cond:
        parts.append(f"Shown when {cond}.")
    if field.help:
        parts.append(_md_cell(field.help))
    return " ".join(parts)


def render_settings_doc() -> str:
    lines: list[str] = [
        "# Installer Settings",
        "",
        "This file is generated from `lib/settings_schema.py` by",
        "`bin/gen-settings-doc.py`. Do not edit it by hand.",
        "",
        "All answers are strings. Booleans are `true` or `false`. Multiline values",
        "are joined with `|` in `config/.env`. A field whose condition is not met is",
        "neither required nor validated.",
        "",
    ]

    for section in SECTIONS:
        meta: list[str] = []
        if section.optional:
            meta.append("optional")
        if section.check:
            meta.append(f"test connector: `{section.check}`")
        suffix = f" ({', '.join(meta)})" if meta else ""

        lines.append(f"## {section.title}{suffix}")
        lines.append("")
        lines.append(section.intro)
        lines.append("")
        lines.append("| Key | Label | Type | Required | Default | Env | Notes |")
        lines.append("|---|---|---|---|---|---|---|")

        for field in section.fields:
            req = "yes" if field.required else "no"
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{field.key}`",
                        _md_cell(field.label),
                        f"`{field.type}`",
                        req,
                        _format_default(field),
                        _format_env(field),
                        _format_notes(field),
                    ]
                )
                + " |"
            )

        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate docs/SETTINGS.md from lib/settings_schema.py")
    parser.add_argument("--check", action="store_true", help="Exit 1 if docs/SETTINGS.md is out of date")
    parser.add_argument("--out", type=Path, default=OUT_PATH, help="Output markdown path")
    args = parser.parse_args(argv)

    rendered = render_settings_doc()
    if args.check:
        if not args.out.exists():
            print(f"{args.out} does not exist. Run: python3 bin/gen-settings-doc.py", file=sys.stderr)
            return 1
        current = args.out.read_text(encoding="utf-8")
        if current != rendered:
            print(f"{args.out} is out of date. Run: python3 bin/gen-settings-doc.py", file=sys.stderr)
            return 1
        return 0

    args.out.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
