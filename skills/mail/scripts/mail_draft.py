#!/usr/bin/env python3
"""mail_draft: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import mail, load_settings, run_tool  # noqa: E402


def handle(args):
    return mail.draft(load_settings(mail.SETTINGS), args.get("to"), args.get("subject"),
                      args.get("body"), args.get("cc"))


if __name__ == "__main__":
    run_tool(handle)
