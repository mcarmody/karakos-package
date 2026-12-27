#!/usr/bin/env python3
"""Write initial persona Markdown files for the main agent from setup answers.

Writes only what the owner actually provided, in plain Markdown:
- ``agents/<agent>/persona/identity.md``: where they live, who else is at home,
  what it should help with, anything else
- ``agents/<agent>/persona/communication.md``: voice and character notes
- ``agents/<agent>/persona/rules.md``: change rule (ask first vs go ahead)

Existing non-empty files are never overwritten. Hostile text (backticks,
``$(...)``, quotes, Markdown headings, ``{{OWNER_NAME}}``) is stored verbatim
as literal text inside blockquotes so it cannot run anything or hijack headings.

    python3 lib/persona_files.py ANSWERS.json --workspace . --agent main
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings_schema as schema  # noqa: E402

VOICE_DESCRIPTIONS = {
    "plain": "Plain: short, no small talk.",
    "warm": "Warm: friendly, still brief.",
    "dry": "Dry: some wit, no fuss.",
    "formal": "Formal: polite and complete.",
}

CHANGE_RULE_TEXT = {
    "ask": (
        "Ask the owner first before changing something on their behalf "
        "(for example, before moving an event, sending mail, or editing files outside your workspace). "
        "This is guidance for how you work, not a technical lock; the permissions of each connected service are the real limit."
    ),
    "go": (
        "Go ahead with routine changes on the owner's behalf, then clearly tell them what you did. "
        "Still respect the permissions of each connected service, and pause if a change looks irreversible or surprising."
    ),
}

OWNER_WORDS_HEADER = "The owner wrote this at setup:"


def _quote_owner_text(text: str) -> str:
    """Format owner-provided text verbatim as a Markdown blockquote."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def _clean_text(answers: dict, key: str) -> str:
    val = answers.get(key)
    if val is None or not isinstance(val, str):
        return ""
    return val.replace("\r\n", "\n").strip()


def _parse_topics(answers: dict) -> list[str]:
    raw = answers.get("help_topics")
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        return [ln.strip() for ln in raw.replace("|", "\n").split("\n") if ln.strip()]
    return []


def render_identity(answers: dict) -> str:
    owner_name = _clean_text(answers, "owner_name")
    location = _clean_text(answers, "location")
    timezone = _clean_text(answers, "timezone")
    household = _clean_text(answers, "household_members")
    topics = _parse_topics(answers)
    extra = _clean_text(answers, "about_extra")

    # Empty answers write no file.
    if not any((location, household, topics, extra)):
        return ""

    parts = ["# Identity"]
    if owner_name:
        parts.append(f"Owner: {owner_name}")
    if location:
        loc_line = f"Where they live: {location}"
        if timezone:
            loc_line += f" ({timezone})"
        parts.append(loc_line)
    elif timezone:
        parts.append(f"Time zone: {timezone}")

    if household:
        parts.append(f"## Who else is at home\n\n{OWNER_WORDS_HEADER}\n\n{_quote_owner_text(household)}")

    if topics:
        topic_lines = "\n".join(f"- {t}" for t in topics)
        parts.append(f"## What to help with\n\n{OWNER_WORDS_HEADER}\n\n{topic_lines}")

    if extra:
        parts.append(f"## Anything else\n\n{OWNER_WORDS_HEADER}\n\n{_quote_owner_text(extra)}")

    return "\n\n".join(parts) + "\n"


def render_communication(answers: dict) -> str:
    voice = _clean_text(answers, "assistant_voice")
    character = _clean_text(answers, "assistant_character")

    if not voice and not character:
        return ""

    parts = ["# Communication"]
    if voice:
        desc = VOICE_DESCRIPTIONS.get(voice, voice)
        parts.append(f"Voice: {desc}")
    if character:
        parts.append(f"## Character notes\n\n{OWNER_WORDS_HEADER}\n\n{_quote_owner_text(character)}")

    return "\n\n".join(parts) + "\n"


def render_rules(answers: dict) -> str:
    rule = _clean_text(answers, "change_rule")
    if not rule or rule not in CHANGE_RULE_TEXT:
        return ""
    return f"# Rules\n\n## Before changing something for the owner\n\n{CHANGE_RULE_TEXT[rule]}\n"


def write_persona_files(workspace: Path, agent: str, answers: dict,
                        mark_first_message: bool = False) -> list[Path]:
    """Write persona files that do not already have non-empty content.

    Returns the list of paths written.
    """
    persona_dir = Path(workspace) / "agents" / agent / "persona"
    rendered = {
        "identity.md": render_identity(answers),
        "communication.md": render_communication(answers),
        "rules.md": render_rules(answers),
    }

    written: list[Path] = []
    any_content = any(rendered.values())
    if any_content or mark_first_message:
        persona_dir.mkdir(parents=True, exist_ok=True)

    for filename, content in rendered.items():
        if not content:
            continue
        target = persona_dir / filename
        if target.exists() and target.read_text(encoding="utf-8").strip():
            continue
        target.write_text(content, encoding="utf-8")
        written.append(target)

    if mark_first_message:
        marker = persona_dir / ".first-message-pending"
        if not marker.exists():
            marker.write_text("pending\n", encoding="utf-8")
            written.append(marker)

    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write persona Markdown files from setup answers")
    ap.add_argument("answers", help="Path to answers JSON file")
    ap.add_argument("--workspace", default=".", help="Workspace root directory")
    ap.add_argument("--agent", required=True, help="Main agent id")
    ap.add_argument("--mark-first-message", action="store_true",
                    help="Create .first-message-pending marker in the persona directory")
    args = ap.parse_args(argv)

    answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    if not isinstance(answers, dict):
        print("answers file must be a JSON object", file=sys.stderr)
        return 2
    write_persona_files(Path(args.workspace), args.agent, answers,
                        mark_first_message=args.mark_first_message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
