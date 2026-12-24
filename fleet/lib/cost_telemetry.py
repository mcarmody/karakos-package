"""cost_telemetry.py - the env a Claude Code child needs to land in the cost ledger.

    env = cost_telemetry.env("build:123")        # dict to merge into subprocess env
    subprocess.run(["claude", "-p", ...], env={**os.environ, **env})

Reads config/cost-telemetry.conf (shared with the shell launchers) and adds
OTEL_RESOURCE_ATTRIBUTES=karakos.agent=<agent>,karakos.host=<host>. A process
that never calls this is recorded as agent=unattributed.
"""
from __future__ import annotations

import os
import re
import socket
from pathlib import Path
import sys
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent      # this file lives in <workspace>/lib
ENV_FILE = _paths.config_file("cost-telemetry.conf")
_BAD = re.compile(r"[^A-Za-z0-9._:/-]")


def _clean(v: str) -> str:
    return _BAD.sub("_", v)


def _file_env(path: Path = ENV_FILE) -> dict:
    out: dict = {}
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


_EFFORT_SUFFIX = re.compile(r"-(low|medium|high|xhigh)$")


def model_effort(model: str | None) -> str | None:
    """The effort level an agy model id carries as its suffix (gemini-4-hydrogen-high -> high), else None."""
    m = _EFFORT_SUFFIX.search(model or "")
    return m.group(1) if m else None


def host_name() -> str:
    return os.environ.get("KARAKOS_HOST") or socket.gethostname().split(".")[0] or "unknown"


def env(agent: str, host: str | None = None, effort: str | None = None) -> dict:
    """Telemetry env for one process. Empty when CLAUDE_CODE_ENABLE_TELEMETRY=0 (kill switch).

    effort, when set, adds karakos.effort=<effort> so the cost ledger row carries the effort level.
    """
    if os.environ.get("CLAUDE_CODE_ENABLE_TELEMETRY") == "0":
        return {}
    e = _file_env()
    attrs = f"karakos.agent={_clean(agent or 'unattributed')},karakos.host={_clean(host or host_name())}"
    if effort:
        attrs += f",karakos.effort={_clean(effort)}"
    e["OTEL_RESOURCE_ATTRIBUTES"] = attrs
    return e


def child_env(agent: str, base: dict | None = None, effort: str | None = None) -> dict:
    """Full environment for a subprocess: `base` (default os.environ) plus env(agent, effort=effort)."""
    return {**(os.environ if base is None else base), **env(agent, effort=effort)}
