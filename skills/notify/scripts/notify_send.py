#!/usr/bin/env python3
"""notify_send: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import notify, load_settings, run_tool  # noqa: E402


def handle(args):
    return notify.send(load_settings(notify.SETTINGS), args.get("title"), args.get("message"))


if __name__ == "__main__":
    run_tool(handle)
