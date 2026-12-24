#!/usr/bin/env python3
"""build_board_embed — one self-updating Discord embed per build.

Used by bin/build-queue-status-watcher.py for the build board channel. The layout
follows the Mirrormere build-queue widget (services/mirrormere-build-queue/):
status chip, title, progress, time, cost, weekly-limit percent, time-result.
The row fields come from server.build_row() so the embed and the widget read
the same numbers.

    render(row, now=None) -> (embed_dict, is_terminal)
"""
from __future__ import annotations

import importlib.util
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
SERVER_PATH = WORKSPACE / "services" / "mirrormere-build-queue" / "server.py"
_SERVER_NAME = "mm_build_queue_server"

# Every build_queue column build_row() reads; a row missing one gets None.
_BUILD_COLUMNS = ("id", "spec", "status", "model", "initiator", "requester", "cost_usd",
                  "duration_ms", "created_at", "started_at", "completed_at")

ICONS = {
    "pending": "⏳",
    "in-flight": "🔨",
    "review": "🔍",
    "nakir-review": "🔍",
    "needs-revision": "↩️",
    "merged": "✅",
    "failed": "❌",
    "cancelled": "⛔",
}
# Widget tone names (services/mirrormere-build-queue/widget/views/widget.html).
TONE_COLORS = {
    "wait": 0x95A5A6,
    "run": 0x3498DB,
    "review": 0x9B59B6,
    "ok": 0x2ECC71,
    "err": 0xE74C3C,
    "warn": 0xE67E22,
    "amber": 0xE67E22,
}
GREY = 0x95A5A6
TERMINAL = ("merged", "failed", "cancelled")
RESULT_ICON = {"under": "🟢", "at": "🔵", "over": "🟠"}

_server = None


def load_server():
    """services/mirrormere-build-queue/server.py, imported by path, cached."""
    global _server
    if _server is None:
        spec = importlib.util.spec_from_file_location(_SERVER_NAME, SERVER_PATH)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[_SERVER_NAME] = mod
        spec.loader.exec_module(mod)
        _server = mod
    return _server


def render(row: dict, now: datetime | None = None) -> tuple[dict, bool]:
    """Embed for one build_queue row; (embed, is_terminal)."""
    server = load_server()
    now = now or datetime.now(timezone.utc)
    full = {c: None for c in _BUILD_COLUMNS}
    full.update(row)
    b = server.build_row(full, now, names={}, live=None)
    status = b["status"]

    lines = [f"**{b['status_label']}** · {b['requester']} · {str(row.get('repo') or '?').rsplit('/', 1)[-1]}"]
    pr_number = row.get("pr_number")
    if pr_number:
        pr_url = row.get("pr_url")
        lines.append(f"[PR #{pr_number}]({pr_url})" if pr_url else f"PR #{pr_number}")
    if "progress_pct" in b:  # in-flight rows only
        pct = b["progress_pct"]
        cells = round(pct / 10)
        label = b["progress_label"]
        if b["over"] and "over estimate" not in label:
            label += ", over estimate"
        lines.append(f"{'▰' * cells}{'▱' * (10 - cells)} {pct}% · {label}")
    if status == "failed" and row.get("error"):
        lines.append(f"⚠ {str(row['error'])[:140]}")

    fields = []

    def add(name: str, value: str) -> None:
        if value:
            fields.append({"name": name, "value": value, "inline": True})

    add("Time", b["time_label"])
    add("Cost", f"**{b['cost_label']}**" if b["cost_label"] else "")
    add("Weekly limit", b["pct_label"])
    if b["time_result"]:
        add("Vs estimate", f"{RESULT_ICON.get(b['time_result'], '')} {b['time_result_label']}".strip())

    stamp_dt = server.parse_ts(full["completed_at"]) if b["finished"] else None
    stamp = (stamp_dt or now).astimezone(timezone.utc).isoformat(timespec="seconds")

    embed = {
        "title": f"{ICONS.get(status, '•')} {b['title']}"[:90],
        "color": TONE_COLORS.get(b["tone"], GREY),
        "description": "\n".join(lines),
        "fields": fields,
        "footer": {"text": f"{str(row['id']).rsplit('-', 1)[-1]} · {b['estimate']}"},
        "timestamp": stamp,
    }
    return embed, status in TERMINAL
