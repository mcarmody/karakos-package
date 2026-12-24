#!/usr/bin/env python3
"""calendar_delete: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import calendar, load_settings, run_tool  # noqa: E402


def handle(args):
    return calendar.delete_event(load_settings(calendar.SETTINGS), args.get("id"))


if __name__ == "__main__":
    run_tool(handle)
