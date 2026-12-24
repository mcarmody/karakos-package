"""Shared writer for Mnemosyne's episodic-capture message log.

Extracted 2026-09-13 from lib/herald/discord_adapter.py so bin/agent-chat-relay.py
(federated channels) can write into the exact same log format/location that
herald-relay's MnemosyneAdapter (bin/herald-relay.py) tails on the Pi.

Before this, federated channels had no path
into Mnemosyne: agent-chat-relay.py never called anything Mnemosyne-related,
and discord_adapter.py's own WATCH_CHANNELS deliberately excludes them
(the comment there says they are covered by bin/agent-chat-relay.py's gate,
which is true for the wake decision and false for memory capture, which that
gate never did). The work in those channels was invisible to consolidation,
patterns, and every other leg's [ACTIVE RECALL]. Mnemosyne must not ignore
the conversations of those agents.
"""

import json
from datetime import datetime
from pathlib import Path

MNEMOSYNE_LOG_DIR = Path("/var/lib/mnemosyne/messages")


def log_mnemosyne_message(
    timestamp: datetime,
    channel_id: int,
    channel_name: str,
    author_id: int,
    author_name: str,
    is_bot: bool,
    content: str,
    message_id: int,
    attachments=None,
):
    """Append one message to Mnemosyne's JSONL log for episodic capture.

    Silent-fails on any error — message delivery/relay behavior must never be
    blocked by a memory-logging problem.
    """
    try:
        MNEMOSYNE_LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = MNEMOSYNE_LOG_DIR / f"messages-{timestamp.strftime('%Y-%m-%d')}.jsonl"

        entry = {
            "v": 1,
            "ts": timestamp.isoformat() + "Z",
            "channel": "discord",
            "channel_id": str(channel_id),
            "channel_name": channel_name,
            "author_id": str(author_id),
            "author_name": author_name,
            "is_bot": is_bot,
            "content": content,
            "message_id": str(message_id),
        }

        if attachments:
            entry["attachments"] = [
                {"filename": a["filename"], "size": a["size"], "content_type": a["content_type"]}
                for a in attachments
            ]

        with open(log_file, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass  # Silent fail - message delivery more important than capture
