#!/usr/bin/env python3
"""agent-chat-digest.py — periodic #agent-chat digest into #lounge.

The cadence: every four hours or fifty messages (whichever is longer) in
#agent-chat, post a tagged summary of at most 400 words (ideally under 250), and nothing overnight.

"Whichever is longer" is the AND, not the OR: the gap between digests is the
later of the two thresholds. Fifty messages inside an hour still waits for the
four hours; four quiet hours with nine messages still waits for the fifty.
Both must be true, which is what keeps this from becoming the firehose it
exists to replace.

This script does the GATING only — deterministic, cheap, no model. When the
gate opens it writes the unseen transcript to a file and enqueues a batch-lane
job that writes the prose and posts it. Nothing here decides what is
interesting.

Cron: 0 0,4,8,12,16,20 * * *  (the 00:00 and 04:00 firings are refused by the
quiet-hours guard below, deliberately: the schedule starts at midnight and the
guard, not the crontab, enforces the quiet window.)
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
WORKSPACE = Path(os.environ.get("AMOS_WORKSPACE") or _paths.home())
STATE_PATH = Path(os.environ["AMOS_WORKSPACE"]) / "data" / "agent-chat-digest-state.json" if os.environ.get("AMOS_WORKSPACE") else _paths.data() / "agent-chat-digest-state.json"
TRANSCRIPT_DIR = Path(os.environ["AMOS_WORKSPACE"]) / "data" / "agent-chat-digests" if os.environ.get("AMOS_WORKSPACE") else _paths.data() / "agent-chat-digests"
PROMPT_PATH = WORKSPACE / "bin" / "prompts" / "agent-chat-digest.md"
LOG_PATH = Path.home() / ".local" / "share" / "amos" / "logs" / "agent-chat-digest.log"


def _agent_chat_id() -> str:
    try:
        data = json.loads((_paths.config() / "agent-chat-relay.json").read_text(encoding="utf-8"))
        chans = data.get("watched") or {}
        return next((k for k, v in chans.items() if k.isdigit() and v == "agent-chat"), "")
    except (OSError, ValueError):
        return ""


AGENT_CHAT_ID = _agent_chat_id()
PACIFIC = ZoneInfo("America/Los_Angeles")

MIN_INTERVAL_SEC = 4 * 60 * 60
MIN_MESSAGES = 50
QUIET_START_HOUR = 0    # inclusive
QUIET_END_HOUR = 7      # exclusive — first eligible hour is 07:00 PT
MAX_FETCH = 400


def log(msg: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(PACIFIC).isoformat(timespec="seconds")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    with LOG_PATH.open("a") as fh:
        fh.write(line + "\n")


def token() -> str:
    tok = os.environ.get("DISCORD_BOT_TOKEN")
    if tok:
        return tok.strip()
    for line in (_paths.home() / ".env").read_text().splitlines():
        if line.startswith("DISCORD_BOT_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("DISCORD_BOT_TOKEN not found")


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.replace(tmp, STATE_PATH)


def fetch_since(after_id: str | None, headers: dict) -> list[dict]:
    """Messages after `after_id`, oldest first. Without one, the last 50."""
    api = "https://discord.com/api/v10/channels/%s/messages" % AGENT_CHAT_ID
    out: list[dict] = []
    if after_id is None:
        r = requests.get(api, headers=headers, params={"limit": 50}, timeout=20)
        r.raise_for_status()
        return list(reversed(r.json()))
    cursor = after_id
    while len(out) < MAX_FETCH:
        r = requests.get(api, headers=headers,
                         params={"limit": 100, "after": cursor}, timeout=20)
        r.raise_for_status()
        batch = list(reversed(r.json()))
        if not batch:
            break
        out.extend(batch)
        cursor = batch[-1]["id"]
        if len(batch) < 100:
            break
    return out[:MAX_FETCH]


def in_quiet_hours(now: datetime) -> bool:
    return QUIET_START_HOUR <= now.hour < QUIET_END_HOUR


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true",
                    help="ignore the interval and message-count gates (still honours quiet hours)")
    ap.add_argument("--ignore-quiet-hours", action="store_true",
                    help="also bypass the 00:00-07:00 PT block; for the very first run only")
    ap.add_argument("--dry-run", action="store_true",
                    help="report the gate decision and write the transcript, enqueue nothing")
    args = ap.parse_args()

    now_pt = datetime.now(PACIFIC)
    if in_quiet_hours(now_pt) and not args.ignore_quiet_hours:
        log(f"quiet hours ({now_pt:%H:%M} PT) — no digest")
        return 0

    headers = {"Authorization": "Bot %s" % token()}
    state = load_state()
    last_id = state.get("last_message_id")
    last_ts = float(state.get("last_digest_ts") or 0.0)

    messages = fetch_since(last_id, headers)
    count = len(messages)
    elapsed = time.time() - last_ts if last_ts else None

    interval_ok = last_ts == 0.0 or elapsed >= MIN_INTERVAL_SEC
    count_ok = count >= MIN_MESSAGES
    if not args.force and not (interval_ok and count_ok):
        log(f"gate closed: {count} messages (need {MIN_MESSAGES}), "
            f"{int(elapsed) if elapsed else 'no'}s since last digest "
            f"(need {MIN_INTERVAL_SEC})")
        return 0
    if count == 0:
        log("nothing new in #agent-chat — no digest")
        return 0

    lines = []
    for m in messages:
        ts = m.get("timestamp", "")[11:16]
        author = (m.get("author") or {}).get("username", "unknown")
        content = (m.get("content") or "").strip() or "(no text)"
        lines.append(f"[{ts}] {author}: {content}")

    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    transcript = TRANSCRIPT_DIR / f"{now_pt:%Y-%m-%dT%H%M}.md"
    transcript.write_text("\n".join(lines) + "\n")
    log(f"gate open: {count} messages -> {transcript}")

    if args.dry_run:
        log("dry run — not enqueuing")
        return 0

    prompt = PROMPT_PATH.read_text() + f"\n\nTranscript file for this digest: {transcript}\n"
    subprocess.run(
        [str(WORKSPACE / "bin" / "cc-enqueue.sh"), "agent-chat-digest",
         "--lane", "batch", "--leg", "amos", "--log", str(LOG_PATH), "--timeout", "900", prompt],
        check=True, cwd=str(WORKSPACE),
    )
    # State advances on ENQUEUE, not on a confirmed post. A failed job costs one
    # skipped digest; the alternative — advancing only on success — would make a
    # crashed job repeat the same window forever.
    save_state({
        "last_message_id": messages[-1]["id"],
        "last_digest_ts": time.time(),
        "last_digest_pt": now_pt.isoformat(timespec="seconds"),
        "last_count": count,
    })
    log(f"enqueued digest job for {count} messages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
