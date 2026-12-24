#!/usr/bin/env python3
"""Shared transcript reader for stop-hook infrastructure.

Spec: specs/commitment-enforcement-via-turn-extension.md
"""

import hashlib
import json
from pathlib import Path


def read_last_blocks(
    transcript_path: Path,
    last_n_lines: int = 200,
) -> tuple[str, str, str | None, str]:
    """
    Read the last N lines of a JSONL transcript.

    Returns (last_user_text, last_assistant_text, last_user_ts, last_user_id).
      last_user_ts: ISO8601 from the user entry's top-level 'timestamp' field, or None.
      last_user_id: first non-empty of uuid / id / SHA1(text)[:16].
    """
    if not transcript_path.exists():
        return "", "", None, ""

    try:
        with transcript_path.open("r") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError):
        return "", "", None, ""

    if not lines:
        return "", "", None, ""

    tail = lines[-last_n_lines:]

    last_user_text = ""
    last_assistant_text = ""
    last_user_ts: str | None = None
    last_user_id = ""

    for raw in tail:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue

        role = obj.get("role")
        content = obj.get("content")
        ts = obj.get("timestamp")

        # Shape 2: event-style {"message": {"role": ..., "content": ...}}
        if not role and isinstance(obj.get("message"), dict):
            inner = obj["message"]
            role = inner.get("role")
            content = inner.get("content")
            if ts is None:
                ts = inner.get("timestamp")

        if not role:
            continue

        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = [
                blk.get("text", "")
                for blk in content
                if isinstance(blk, dict) and blk.get("type") == "text"
            ]
            text = "\n".join(p for p in parts if p)

        if not text:
            continue

        if role == "user":
            last_user_text = text
            last_user_ts = ts if isinstance(ts, str) else None
            uid = obj.get("uuid") or obj.get("id")
            if not uid:
                uid = hashlib.sha1(text.encode()).hexdigest()[:16]
            last_user_id = str(uid)
        elif role == "assistant":
            last_assistant_text = text

    return last_user_text, last_assistant_text, last_user_ts, last_user_id
