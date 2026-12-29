"""Load an agent's voice reminder and a few random exemplars.

Files sit in agents/<id>/: voice_reminder.md, voice_talker.md (the "talker"
variant) and voice_exemplars.md, entries separated by lines holding only "---".
"""
from __future__ import annotations

import os
import random
import re
from pathlib import Path

from paths import workspace_root

MAX_REMINDER_CHARS = 1500
MAX_EXEMPLAR_CHARS = 600
DEFAULT_EXEMPLARS = 2


def _cap(text: str, limit: int) -> str:
    """Cut to `limit` characters at the last line break that fits; a single
    line longer than the limit is cut mid-line."""
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", 0, limit + 1)
    return text[:cut if cut > 0 else limit].rstrip()


def _env_count() -> int:
    try:
        return max(0, int(os.environ.get("KARAKOS_VOICE_EXEMPLARS", DEFAULT_EXEMPLARS)))
    except ValueError:
        return DEFAULT_EXEMPLARS


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def load(agent_id: str, exemplars: int | None = None, root: str | Path | None = None,
         variant: str = "reminder") -> str:
    """The reminder text plus random exemplars. A bad agent id or a missing or
    empty file returns "" (never an error).

    exemplars: how many to pick; None reads KARAKOS_VOICE_EXEMPLARS.
    variant: "talker" reads voice_talker.md, or voice_reminder.md when that is
    missing or empty.
    """
    agent = (agent_id or "").strip()
    if not agent or "/" in agent or agent.startswith("."):
        return ""
    base = Path(root if root is not None else workspace_root()) / "agents" / agent
    reminder = _read(base / "voice_talker.md") if variant == "talker" else ""
    reminder = reminder or _read(base / "voice_reminder.md")
    if not reminder:
        return ""
    parts = [_cap(reminder, MAX_REMINDER_CHARS)]
    count = _env_count() if exemplars is None else max(0, exemplars)
    entries = [e.strip() for e in re.split(r"(?m)^---[ \t]*$", _read(base / "voice_exemplars.md"))
               if e.strip()]
    if entries and count:
        picked = random.sample(entries, min(count, len(entries)))
        parts.append("Exemplars of the register (take the rhythm, not the words):\n\n"
                     + "\n\n".join(_cap(e, MAX_EXEMPLAR_CHARS) for e in picked))
    return "\n\n".join(parts)
