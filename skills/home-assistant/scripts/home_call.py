#!/usr/bin/env python3
"""home_call: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import home_assistant, load_settings, run_tool  # noqa: E402


def handle(args):
    return home_assistant.call(load_settings(home_assistant.SETTINGS), args.get("entity_id"),
                               args.get("service"), args.get("data"))


if __name__ == "__main__":
    run_tool(handle)
