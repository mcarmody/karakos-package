#!/usr/bin/env python3
"""calendar_add: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import calendar, load_settings, run_tool  # noqa: E402


def handle(args):
    return calendar.add_event(load_settings(calendar.SETTINGS), args.get("title"), args.get("start"),
                              args.get("end"), args.get("location"), args.get("description"),
                              args.get("calendar"))


if __name__ == "__main__":
    run_tool(handle)
