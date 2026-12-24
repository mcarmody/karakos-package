"""spawn_commit — is a fix live in a running session?

The supervisor writes state/spawn-commits/<agent>.json at every spawn
(supervisor.py _record_spawn_commit): the workspace HEAD sha the session's
prompt, hooks and house-style were loaded from. check() answers whether a fix
commit is an ancestor of that sha.

state/ is gitignored and per-host (CLAUDE.md, TARTARUS). A Pi-resident agent's
record lives on the Pi, so a read from any other host goes over ssh. The
reverse is not covered: a desktop-host agent checked from the Pi reads locally,
finds nothing, and reports "unknown" -- acceptable, because unknown never
counts as live.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import hosts as _hosts  # noqa: E402
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
PI_NODENAME = os.environ.get("SPAWN_COMMIT_PI_NODENAME", _hosts.hostname("pi"))
PI_SSH_ALIAS = os.environ.get("SPAWN_COMMIT_PI_SSH_ALIAS", "pi")
PI_WORKSPACE = _hosts.workspace("pi")


def agent_host(agent: str) -> str:
    """Host a shard runs on per data/shards.json. A shard with no `host`
    (herald), an unknown name, or any read error is "pi"."""
    try:
        shards = json.loads((_paths.data() / "shards.json").read_text())["shards"]
        return shards.get(agent.split("__")[0], {}).get("host") or "pi"
    except Exception:
        return "pi"


def load_record(agent: str) -> dict | None:
    try:
        if agent_host(agent) == "pi" and os.uname().nodename != PI_NODENAME:
            p = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", PI_SSH_ALIAS,
                 "cat", f"{PI_WORKSPACE}/state/spawn-commits/{agent}.json"],
                capture_output=True, text=True, timeout=20,
            )
            if p.returncode != 0:
                return None
            rec = json.loads(p.stdout)
        else:
            rec = json.loads((_paths.state() / "spawn-commits" / f"{agent}.json").read_text())
        return rec if isinstance(rec, dict) else None
    except Exception:
        return None


def check(fix_sha: str, agent: str) -> tuple[str, str]:
    """Return (verdict, detail); verdict is live | pending-restart | unknown."""
    rec = load_record(agent)
    if not rec or not rec.get("sha"):
        return "unknown", f"no spawn record for {agent}"
    sha = str(rec["sha"])
    try:
        when = datetime.fromtimestamp(float(rec["spawn_time"])).astimezone().isoformat(timespec="minutes")
    except Exception:
        when = "unknown time"
    try:
        p = subprocess.run(
            ["git", "-C", str(WORKSPACE), "merge-base", "--is-ancestor", fix_sha, sha],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        return "unknown", str(e).splitlines()[0] if str(e) else type(e).__name__
    if p.returncode == 0:
        return "live", f"{agent} spawned at {sha[:9]} ({when}), which contains {fix_sha[:9]}"
    if p.returncode == 1:
        return "pending-restart", (
            f"{agent} spawned at {sha[:9]} ({when}), before {fix_sha[:9]}; respawn it first")
    lines = p.stderr.strip().splitlines()
    return "unknown", lines[0] if lines else f"git merge-base exited {p.returncode}"
