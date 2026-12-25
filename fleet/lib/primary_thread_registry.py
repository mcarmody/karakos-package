"""primary_thread_registry.py — desktop-local overlay of auto-onboarded
primary (`amos`) Discord threads.

specs/2026-09-14-crab-cavern-channel-split.md section 6, "generalizing to
the primary." Same shape and same reasoning as lib/crab_cavern_registry.py
(read that module's docstring for the full desktop/Pi split rationale) —
this is a DELIBERATELY SEPARATE file, not a reuse of that one, for a
specific reason: amos_supervisor.py's crab_cavern_channel_name() and
scripts/discord_post.py's prime-guard both key off
crab_cavern_registry.load_overlay() to decide "is this channel on the shared
external server, and therefore pump-muted / external-guild / final-post-only." A
primary thread id landing in THAT file would silently pick up all of
those rules (pump muted, wake notice suppressed, and per
_guard_prime_offserver's PRIME_IDENTITIES check the reply refused outright
with PrimeMayNotPostError), exactly the class of silent-drop bug this spec's
"Lessons from the shared-server build" section warns against repeating. The
primary's threads want none of that: they stream normally, keep their wake
notice, and post as prime. A separate file makes "which onboarding list is
this channel in" the only thing that has to be right, instead of a second
flag inside a shared list.

Written by bin/hive-wake-watcher.py's discover_new_primary_thread() (module
docstring there has the discovery heuristic — inferred from message_queue
shape, since neither this process nor the watcher has a live Discord
connection or the real Thread object discord_adapter.py sees). Read by:
  - bin/hive-wake-watcher.py's session_workers(), to spin up / wake a
    session-scoped worker for an onboarded thread, same as the Crab
    Cavern overlay.
  - projects/pty-supervisor/amos_supervisor.py's session_scoped_exclusions(),
    so the primary's own always-warm process stops claiming a thread's rows
    once that thread has its own dedicated worker (specs/...-channel-split.md
    section 6, item 1 in "Genuinely still open" — the claim-scoping half of
    generalizing to the primary; see that function's docstring for why this
    is the one change that had to happen before any of the rest was safe).

Format on disk, and every function's contract, is identical to
crab_cavern_registry.py — see that module for the on-disk shape
({"<id>": "<id>"}, an identity map) and the load_overlay(path=None) default-
binding note (monkeypatch safety in tests)."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import os
import sys
_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

try:  # package import (`from lib import ...`) or bare (lib/ on sys.path)
    from . import thread_registry as _core
except ImportError:
    import thread_registry as _core

WORKSPACE_ROOT = Path(os.path.abspath(__file__)).parent.parent
REGISTRY_PATH = _paths.state() / "primary-onboarded-threads.json"

# Genuinely still open (spec section 6, item 1): unbounded ad-hoc thread
# onboarding means unbounded panes. Cap the REGISTRY (not concurrently-alive
# processes — idle_timeout already bounds those) so a runaway mention storm
# across many distinct threads can't accumulate entries forever. A cap hit
# just means "no NEW thread gets its own session this cycle" — the message
# still lands with the always-warm primary process, unscoped, same as
# today's un-threaded behavior; nothing is dropped.
MAX_ONBOARDED_THREADS = 12


def load_overlay(path: Optional[Path] = None) -> Dict[str, str]:
    """Returns {} if there is no overlay yet, or the file is corrupt — see
    crab_cavern_registry.load_overlay's docstring for why path=None (not a
    REGISTRY_PATH default) is deliberate."""
    if path is None:
        path = REGISTRY_PATH
    return _core.load_overlay_file(path)


def register_thread(thread_id: str, path: Optional[Path] = None) -> bool:
    """Add thread_id to the overlay (identity-mapped to itself). Returns
    True if newly added, False if already present or if the registry is
    already at MAX_ONBOARDED_THREADS (the cap above — a full registry
    refuses new entries rather than growing without bound; the caller logs
    this as "not onboarded, at cap" rather than treating it as a write
    failure). Best-effort write, same posture as crab_cavern_registry."""
    if path is None:
        path = REGISTRY_PATH
    return _core.register_id(thread_id, path, max_entries=MAX_ONBOARDED_THREADS)
