#!/usr/bin/env python3
"""mail_search: see ../SKILL.md. TOOL_ARGS in, JSON out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from connectors import mail, load_settings, run_tool, untrusted  # noqa: E402


def handle(args):
    found = mail.search(load_settings(mail.SETTINGS), args.get("sender"), args.get("subject"),
                        args.get("text"), args.get("unread") is True, args.get("since"),
                        args.get("limit"))
    return {"count": len(found), "messages": untrusted("mail", found)}


if __name__ == "__main__":
    run_tool(handle)
