#!/usr/bin/env python3
"""home_states: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import home_assistant, load_settings, run_tool, untrusted  # noqa: E402


def handle(args):
    found = home_assistant.states(load_settings(home_assistant.SETTINGS), args.get("area"),
                                  args.get("domain"), args.get("name"))
    out = {"count": len(found["states"]), "states": untrusted("home", found["states"])}
    if found["truncated"]:
        out["truncated"] = True
    return out


if __name__ == "__main__":
    run_tool(handle)
