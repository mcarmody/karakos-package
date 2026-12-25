#!/usr/bin/env python3
"""Which transport hosts a shard: the PTY supervisor (`pty`, the default) or karakos-host (`stream`).

One reader of data/shards.json `"transport"` for everything that must NOT revive, restart or alert on a PTY
supervisor whose shard has moved to karakos-host (SIRANNON stage 4, docs/sirannon-primary-flip.md): the PTY
supervisor's own startup guard, the gitops restarter, the cron heartbeat checks, restart-service.sh, the 05:58
restart cron line, leg-recover.sh.

Same rule as bin/hive-wake-watcher.py is_stream_worker and projects/pty-supervisor/karakos_host.load_config:
a session_workers entry's own `"transport"` wins when it has the key, else the shard's, else `pty`.
SHARDS_REGISTRY_PATH overrides the registry file (tests), as karakos_host.registry_path does.

Fails open to `pty`: an unreadable or missing registry never reports `stream`, so a broken file can only leave
today's behaviour in place, never silently skip a restart that a PTY leg needs.

CLI (for shell callers):
    python3 lib/shard_transport.py <shard> [--session-key KEY] [--quiet]
  prints the transport; exit 0 when it is `stream`, 1 when it is `pty` (so `if shard_transport.py amos -q; then skip`).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Optional

WORKSPACE = pathlib.Path(os.environ.get("WORKSPACE") or pathlib.Path(os.path.abspath(__file__)).parent.parent)


def registry_path(workspace: Optional[pathlib.Path] = None) -> pathlib.Path:
    override = os.environ.get("SHARDS_REGISTRY_PATH")
    if override and pathlib.Path(override).exists():
        return pathlib.Path(override)
    return (workspace or WORKSPACE) / "data" / "shards.json"


def shard_transport(shard: str, session_key: Optional[str] = None, *,
                    workspace: Optional[pathlib.Path] = None, shards: Optional[dict] = None) -> str:
    """`stream` or `pty` for the shard (or one of its session_workers when session_key is given)."""
    try:
        if shards is None:
            shards = json.loads(registry_path(workspace).read_text(encoding="utf-8")).get("shards", {})
        spec = shards.get(shard)
        if not isinstance(spec, dict):
            return "pty"
        worker = {}
        if session_key:
            w = (spec.get("session_workers") or {}).get(str(session_key))
            worker = w if isinstance(w, dict) else {}
        value = worker["transport"] if (session_key and "transport" in worker) else spec.get("transport")
        return "stream" if value == "stream" else "pty"
    except Exception:
        return "pty"


def is_stream_shard(shard: str, *, workspace: Optional[pathlib.Path] = None) -> bool:
    return shard_transport(shard, None, workspace=workspace) == "stream"


def shard_for_pty_unit(unit: str) -> Optional[str]:
    """`amos-pty-supervisor[.service]` -> `amos`; None when the name is not a `<shard>-pty-supervisor` unit."""
    name = unit[:-len(".service")] if unit.endswith(".service") else unit
    suffix = "-pty-supervisor"
    return name[:-len(suffix)] if name.endswith(suffix) and len(name) > len(suffix) else None


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    quiet = "-q" in argv or "--quiet" in argv
    key = None
    if "--session-key" in argv:
        i = argv.index("--session-key")
        key = argv[i + 1] if i + 1 < len(argv) else None
        args = [a for a in args if a != key]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    t = shard_transport(args[0], key)
    if not quiet:
        print(t)
    return 0 if t == "stream" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
