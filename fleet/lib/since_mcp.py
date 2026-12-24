"""MCP tool wrapper for bin/since (AMON HEN, deterministic "what happened
since X" lookup -- specs/2026-09-28-amon-hen-since.md).

Thin dispatcher, same shape as lib/mazarbul_mcp.py and lib/build_queue_mcp.py:
this module has no logic of its own -- it loads bin/since (an executable
script, not importable by its bare name since it carries no .py suffix) as
a module and calls its own parse_when()/run_since() directly, in-process.
No ssh forwarding of its own: bin/since's own section collectors already
reach the Pi per-section where a source lives there (build_queue.db,
journalctl on herald-relay/dashboard.service), so this tool runs the same
on every host and needs no PI_RESIDENT entry.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json as _json
import os
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
import principals as _principals  # noqa: E402

def _principal_first(index: int, fallback: str) -> str:
    ids = _principals.principal_discord_ids()
    if len(ids) > index:
        parts = str((_principals.principal_for(ids[index]) or {}).get("display") or "").split()
        if parts:
            return parts[0]
    return fallback

_PRIMARY_NAME = _principal_first(0, "the principal")
_SECOND_NAME = _principal_first(1, "the second principal")

WORKSPACE = _paths.home()
_BIN_SINCE = WORKSPACE / "bin" / "since"

_since_mod = None


def _mod():
    """Lazily load bin/since as a module (cached after first call)."""
    global _since_mod
    if _since_mod is not None:
        return _since_mod
    loader = importlib.machinery.SourceFileLoader("since_impl", str(_BIN_SINCE))
    spec = importlib.util.spec_from_loader("since_impl", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("since_impl", mod)
    loader.exec_module(mod)
    _since_mod = mod
    return mod


def tool_since(when: str, until: str = "now", as_json: bool = False) -> str:
    if not when:
        return "Error: 'when' is required, e.g. '6h', 'yesterday 18:00', 'friday'"
    try:
        m = _mod()
    except (OSError, SyntaxError) as e:
        return f"Error: could not load bin/since: {e}"

    now = m._now_pacific()
    try:
        since_dt = m.parse_when(when, now=now)
    except ValueError as e:
        return f"Error: {e}"
    try:
        until_dt = m.parse_when(until, now=now)
    except ValueError as e:
        return f"Error: --until: {e}"
    if since_dt > until_dt:
        return f"Error: since ({m.fmt_dt(since_dt)}) is after until ({m.fmt_dt(until_dt)})"

    sections = m.run_since(since_dt, until_dt)

    if as_json:
        return _json.dumps({
            "since": m.fmt_dt(since_dt),
            "until": m.fmt_dt(until_dt),
            "sections": {s.name: s.to_json() for s in sections},
        })

    lines = [f"Since {m.fmt_dt(since_dt)} until {m.fmt_dt(until_dt)}:", ""]
    for s in sections:
        lines.append(s.to_text())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


SINCE_TOOL_DEF = {
    "name": "since",
    "description": (
        "AMON HEN: deterministic \"what happened since X\" lookup -- no model "
        "calls, every fact read straight from its source (builds, PRs, the "
        "MAZARBUL ledger, cron health, service restarts, the taskboard, "
        "items waiting on " + _PRIMARY_NAME + "/" + _SECOND_NAME + ", LEMBAS skips, MAHANAXAR usage). Each "
        "section is independently tolerant of its source being unavailable. "
        "Use this before summarizing 'what happened while I was away' or "
        "'what's changed since <time>' -- see skills/catch-up/SKILL.md."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "when": {
                "type": "string",
                "description": (
                    "Start of the window: an ISO datetime/date, a bare clock "
                    "time ('2pm'), 'yesterday'/'yesterday 18:00', a weekday "
                    "name ('friday'), or a relative offset ('3h', '2d', '1w'). "
                    "Pacific time."
                ),
            },
            "until": {
                "type": "string",
                "description": "End of the window, same formats as 'when'. Default: 'now'.",
            },
            "as_json": {
                "type": "boolean",
                "description": "Return machine-readable JSON instead of plain text.",
            },
        },
        "required": ["when"],
    },
}


if __name__ == "__main__":
    # Remote half of lib/pi_forward.py's stdin-call contract, kept for
    # parity/testability even though this tool is not PI_RESIDENT (see
    # module docstring -- it never needs to run over there specifically).
    if "--stdin-call" in sys.argv:
        try:
            call = _json.loads(sys.stdin.read() or "{}")
        except ValueError as e:
            print(_json.dumps({"result": f"Error: bad forwarded call: {e}"}))
            sys.exit(2)
        call_args = call.get("args") or {}
        result = tool_since(
            when=call_args.get("when"),
            until=call_args.get("until", "now"),
            as_json=call_args.get("as_json", False),
        )
        print(_json.dumps({"result": result}))
