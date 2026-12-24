#!/usr/bin/env python3
"""mail_read: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import mail, load_settings, run_tool, untrusted  # noqa: E402


def handle(args):
    message = mail.read(load_settings(mail.SETTINGS), args.get("id"))
    return {"message": untrusted("mail", message)}


if __name__ == "__main__":
    run_tool(handle)
