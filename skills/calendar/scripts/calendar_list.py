#!/usr/bin/env python3
"""calendar_list: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import calendar, load_settings, run_tool, untrusted  # noqa: E402


def handle(args):
    found = calendar.list_events(load_settings(calendar.SETTINGS), args.get("from"), args.get("to"))
    out = {"count": len(found["events"]), "events": untrusted("calendar", found["events"])}
    if found["problems"]:
        out["problems"] = found["problems"]
    if found["truncated"]:
        out["truncated"] = True
    return out


if __name__ == "__main__":
    run_tool(handle)
