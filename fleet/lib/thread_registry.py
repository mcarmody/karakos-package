"""thread_registry.py — the shared mechanics of the desktop-local onboarding
overlays (ANDURIL consolidation, 2026-09-30).

lib/crab_cavern_registry.py (shared external server channels) and
lib/primary_thread_registry.py (primary `amos` threads) used to carry
byte-for-byte copies of the same two functions. Those bodies live here once.

What stays in the two named modules, deliberately:
  * their own REGISTRY_PATH attribute, because callers and tests monkeypatch it
    per module (and the two files MUST stay separate on disk — see
    primary_thread_registry's docstring: a primary thread id landing in the
    external server file would inherit pump-mute and prime-guard rules);
  * their own load_overlay / register_* names, patched independently by tests;
  * crab_cavern_registry's channel/guild id constants.
So the named modules are thin wrappers that resolve their *current* module
REGISTRY_PATH at call time and delegate here. Do not add a default path
here: the path=None lookup must happen in the wrapper (monkeypatch safety).

On-disk shape: {"<id>": "<id>"}, an identity map.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional


def load_overlay_file(path: Path) -> Dict[str, str]:
    """{} if the file is missing, corrupt or not a JSON object; never raises."""
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def register_id(entry_id: str, path: Path, max_entries: Optional[int] = None) -> bool:
    """Add entry_id (identity-mapped to itself). True if newly added; False if
    already present, if the overlay is at max_entries, or if the write failed.
    Best-effort atomic write (tmp + replace)."""
    entry_id = str(entry_id)
    overlay = load_overlay_file(path)
    if entry_id in overlay:
        return False
    if max_entries is not None and len(overlay) >= max_entries:
        return False
    overlay[entry_id] = entry_id
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(overlay))
        tmp.replace(path)
    except OSError:
        return False
    return True
