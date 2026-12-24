"""discord_outbox.py — durable retry queue for scripts/discord_post.py's
external-server posting path.

The design is a full disk-backed queue rather than a small bounded retry:
queue with backoff beats silent drops. It does NOT weaken the rule that the
claim check blocks: every retry still goes through
speaking_banana.claim_for_post() and can still be refused; this module
only stops a refusal from discarding the content.

Only #agent-chat can ever land here.
scripts/discord_post.py's post_message() calls claim_for_post() — the only
thing that can raise BananaBlocked — inside `if channel_id ==
CHANNELS["agent-chat"]:` alone. #lounge is also in
EXTERNAL_GUILD_CHANNELS, but that set only gates the leak-redaction and
prime-off-server guards, which never raise BananaBlocked; #lounge posts
never call claim_for_post at all, so they cannot block and have nothing to
queue. This module is keyed by channel_id anyway (in case that ever
changes), but in today's code only #agent-chat can ever populate it.

Layout under state/discord-outbox/<channel_id>/:
  pending/  — one JSON file per message waiting for the banana claim to
              free: {"channel_id", "content", "subject", "account",
              "force_no_envelope", "reply_to_message_id", "force_external",
              "blocked_by", "enqueued_at", "attempts", "next_attempt_ts",
              "last_error", "escalated_at"}
  sent/     — moved here once a retry's post_message() call actually posts
  dead/     — corrupt records only (unreadable JSON) — a genuine
              BananaBlocked NEVER dead-letters here; "never drop" means a
              blocked item stays in pending forever, escalating instead of
              disappearing (see escalate_if_stale). A retry that fails for
              a reason OTHER than BananaBlocked (a guard exception, a
              Discord API error, a network error) DOES dead-letter here —
              replaying a whole post_message() call as a blind retry risks
              re-sending an already-delivered chunk (post_message splits
              long messages and can return None after chunk 1 succeeded
              but chunk 2 failed — see _split_message/_balance_fences in
              discord_post.py, and the 2026-08-15 doubled-morning-report
              scar in post_message's own success-log comment). Only
              BananaBlocked is a well-understood, safe-to-repeat failure
              mode; anything else gets one loud escalation and stops.

Filenames are `<enqueued_at ms, zero-padded>-<8 hex>.json` so a plain
sorted glob is FIFO order. That ordering is what requirement 3 (post in
original order, not race) actually rests on: the retry driver only ever
attempts the OLDEST pending item in a channel, and stops that channel's
pass the moment an attempt is still blocked — it never skips ahead to a
newer item in the same channel, even if the newer one might theoretically
squeeze through.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Optional

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.environ.get("AMOS_WORKSPACE") or _paths.home())
OUTBOX_ROOT = Path(os.environ["AMOS_WORKSPACE"]) / "state" / "discord-outbox" if os.environ.get("AMOS_WORKSPACE") else _paths.state() / "discord-outbox"
_LIVE_OUTBOX_ROOT = OUTBOX_ROOT
LOCK_PATH = Path(os.environ["AMOS_WORKSPACE"]) / "state" / "discord-outbox.lock" if os.environ.get("AMOS_WORKSPACE") else _paths.state() / "discord-outbox.lock"

# Cron runs this driver `--once` on a fixed floor (config/crontab.known-good,
# "discord-outbox-retry", every 1 minute) — see bin/discord-outbox-retry.py.
# A sub-60s backoff number would be dishonest: the driver can't attempt an
# item any sooner than the next minute tick fires, no matter what
# next_attempt_ts says. So the schedule starts AT that floor: 60s, 120s,
# 240s, capped at 300s (5 min). speaking_banana.HARD_CEILING_SEC is 90s, so
# a claim that frees on its own ceiling is already caught by attempt 2
# (t=180s) in the common case, and the 5-minute cap after that is "keep
# checking without hammering the shared claim API," not a deadline.
BACKOFF_FLOOR_SEC = 60.0
BACKOFF_CAP_SEC = 300.0

# "Never drop" (the whole point of Option B) does not mean "never say
# anything." An item still stuck past this age escalates loudly instead of
# quietly retrying forever unheard — default 45 minutes, configurable per
# the task's ask for a sensible, overridable ceiling. Re-escalates every
# MAX_AGE_SEC again after the first, so a long outage nags repeatedly
# rather than alerting once and going quiet.
MAX_AGE_SEC = float(os.environ.get("DISCORD_OUTBOX_MAX_AGE_SEC", 45 * 60))

# Where an escalation about a stuck item gets posted. #system is "operator
# infra alerts (LKGC rejections, watchdog trips)" per scripts/discord_post.py
# CHANNELS — exactly this shape of alert, and NOT #agent-chat or #lounge
# (posting the escalation to the shared server would just be another message that
# can itself get banana-blocked).
ESCALATE_CHANNEL = "system"


def log(msg: str) -> None:
    print(msg, flush=True)


def _channel_dir(channel_id: str) -> Path:
    return OUTBOX_ROOT / str(channel_id)


def _pending_dir(channel_id: str) -> Path:
    return _channel_dir(channel_id) / "pending"


def _sent_dir(channel_id: str) -> Path:
    return _channel_dir(channel_id) / "sent"


def _dead_dir(channel_id: str) -> Path:
    return _channel_dir(channel_id) / "dead"


def enqueue(
    *,
    channel_id: str,
    content: str,
    subject: Optional[str],
    account: Optional[str],
    force_no_envelope: bool,
    reply_to_message_id: Optional[str],
    force_external: bool,
    blocked_by: str,
) -> str:
    """Persist a blocked post for retry. Returns the pending file's name
    (the id to reference it by in logs)."""
    if os.environ.get("KARAKOS_SELF_TEST") and not os.environ.get("KARAKOS_SELF_TEST_POST"):
        # self-test kill switch (bin/self-test): record the attempt, queue nothing.
        with open(os.environ.get("KARAKOS_SELF_TEST_SENDLOG", os.devnull), "a") as fh:
            fh.write("\tdiscord_outbox.enqueue\t%s\n" % channel_id)
        return "self-test-suppressed"
    # A test must never write into the LIVE outbox: the cron driver replays
    # every pending item through the real requests.post, whatever the test
    # monkeypatched in its own process. A test's post_message() once hit a real
    # banana claim held by another agent, enqueued its fixture here, and the
    # retry cron posted the fixture to the external server. Tests that exercise
    # the queue monkeypatch OUTBOX_ROOT to a tmp dir, which this allows.
    if os.environ.get("PYTEST_CURRENT_TEST") and OUTBOX_ROOT == _LIVE_OUTBOX_ROOT:
        raise RuntimeError(
            "discord_outbox.enqueue called under pytest against the live "
            f"outbox ({OUTBOX_ROOT}); monkeypatch discord_outbox.OUTBOX_ROOT "
            "to a tmp dir, or stub the banana claim")
    pending = _pending_dir(channel_id)
    pending.mkdir(parents=True, exist_ok=True)
    now = time.time()
    name = f"{int(now * 1000):015d}-{uuid.uuid4().hex[:8]}.json"
    record = {
        "channel_id": str(channel_id),
        "content": content,
        "subject": subject,
        "account": account,
        "force_no_envelope": force_no_envelope,
        "reply_to_message_id": reply_to_message_id,
        "force_external": force_external,
        "blocked_by": blocked_by,
        "enqueued_at": now,
        "attempts": 0,
        "next_attempt_ts": now + BACKOFF_FLOOR_SEC,
        "last_error": f"BananaBlocked: {blocked_by} holds the claim",
        "escalated_at": None,
    }
    path = pending / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2))
    os.replace(tmp, path)
    return name


def backoff(attempts: int) -> float:
    """60s, 120s, 240s, capped at 300s — see BACKOFF_FLOOR_SEC's comment
    for why the floor matches the cron cadence rather than being shorter."""
    return min(BACKOFF_CAP_SEC, BACKOFF_FLOOR_SEC * (2 ** max(0, attempts - 1)))


def pending_channels() -> list[str]:
    if not OUTBOX_ROOT.is_dir():
        return []
    return [p.name for p in OUTBOX_ROOT.iterdir() if p.is_dir() and (p / "pending").is_dir()]


def oldest_pending(channel_id: str) -> Optional[Path]:
    """The single oldest pending file for `channel_id`, or None. Filenames
    are ms-timestamp-prefixed, so a lexical sort is a chronological sort —
    this is the ordering guarantee (requirement 3)."""
    pending = _pending_dir(channel_id)
    if not pending.is_dir():
        return None
    files = sorted(pending.glob("*.json"))
    return files[0] if files else None


def escalate_if_stale(record: dict, path: Path, post_to_channel_fn) -> dict:
    """If `record` has been pending longer than MAX_AGE_SEC and hasn't been
    escalated (or was last escalated more than MAX_AGE_SEC ago), post a loud
    alert to #system and stamp escalated_at. Returns the (possibly
    unmodified) record; caller is responsible for persisting it."""
    now = time.time()
    age = now - record["enqueued_at"]
    if age < MAX_AGE_SEC:
        return record
    last_escalated = record.get("escalated_at")
    if last_escalated and (now - last_escalated) < MAX_AGE_SEC:
        return record
    minutes = int(age // 60)
    msg = (
        f":rotating_light: **Discord outbox: item stuck {minutes}m** — "
        f"channel {record['channel_id']}, subject={record.get('subject')!r}, "
        f"blocked by {record.get('blocked_by')!r}, {record.get('attempts', 0)} "
        f"retries so far, last error: {record.get('last_error')}. Still queued "
        f"(never dropped) at state/discord-outbox/{record['channel_id']}/pending/"
        f"{path.name} — this is a loud nag, not a failure; it will keep "
        f"retrying and keep nagging every {int(MAX_AGE_SEC // 60)}m until it "
        f"posts or someone intervenes."
    )
    log(f"  ESCALATE {path.name}: stuck {minutes}m, blocked_by={record.get('blocked_by')!r}")
    try:
        post_to_channel_fn(ESCALATE_CHANNEL, msg)
    except Exception as e:  # noqa: BLE001 — an escalation failure must not crash the retry pass
        log(f"  ESCALATE post failed (item stays queued regardless): {e}")
    record["escalated_at"] = now
    return record
