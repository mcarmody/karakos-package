"""Which project channel a HÁMA card posts in, and whose session gets the answer (principal, 2026-12-29).

config/hama.json `project_channels` maps a channel name to {"prefixes": [...], "covers": "..."}. Each of
those channels has its own session, so an answer poked with that reply channel is read there and the
result is reported there. A card names its project with `project`; without it the key's prefix (the part
before the first colon) decides. Everything else goes to the primary's channel.
"""
import json
import os
from pathlib import Path

import paths

PRIMARY = "admin"


def project_channels() -> dict:
    env = os.environ.get("HAMA_REVIEW_CONFIG", "").strip()
    path = Path(env).expanduser() if env else paths.home() / "config" / "hama.json"
    try:
        found = json.loads(path.read_text(encoding="utf-8")).get("project_channels")
    except (OSError, ValueError, AttributeError):
        return {}
    return found if isinstance(found, dict) else {}


def answer_channel(rec: dict) -> str:
    """The channel name for `rec` (a suggestion or a raised line). An unknown project falls back to the prefix."""
    known = project_channels()
    project = rec.get("project")
    if project == PRIMARY or project in known:
        return project
    prefix = str(rec.get("key") or "").split(":", 1)[0]
    for name, entry in known.items():
        if isinstance(entry, dict) and prefix in (entry.get("prefixes") or []):
            return name
    return PRIMARY
