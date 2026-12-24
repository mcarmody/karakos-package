"""CI billing hold — config/ci-hold.json.

A hold covers the case where GitHub Actions stops starting jobs for an account
reason: every run on master then reads `failure` with zero steps executed, and
warnings about it are not wanted until the date in the config.

Two consumers:
- bin/gitops-pull-and-restart.py: a billing refusal is not a test verdict.
  While the hold is active the poller pulls the head as UNVERIFIED and logs
  it, instead of recording it red and paging Herald.
- bin/check-cron-heartbeats.py: the master-ci watch reads a billing-refused
  run as healthy (with the reason in the message) while the hold is active.

After `until`, both fall back to normal red handling with no code change.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
import sys
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[2] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

CONFIG = _paths.config_file("ci-hold.json")

_DEFAULT_MATCH = (
    "not started because recent account payments have failed",
    "spending limit needs to be increased",
)


def load() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def hold_until() -> date | None:
    raw = load().get("until")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


def hold_active(today: date | None = None) -> bool:
    until = hold_until()
    if until is None:
        return False
    return (today or datetime.now().date()) < until


def is_billing_text(text: str) -> bool:
    t = (text or "").lower()
    return any(m.lower() in t for m in (load().get("match") or _DEFAULT_MATCH))


def is_billing_job(job: dict) -> bool:
    """A job the runner refused: failed with no steps executed."""
    return job.get("conclusion") == "failure" and not job.get("steps")
