#!/usr/bin/env python3
"""stop-repo-state-claim.py — Stop hook: a reply that states a repo's commit count or freshness checks it first.

A repo's size is true when it is measured and goes stale soon after. An agent
calls a repo "a fresh one-commit repo" because that was true at creation, while
the repo has five commits by the time the reply goes out. This blocks ONCE per
turn when the final reply states a repo's commit count or freshness ("fresh
one-commit repo", "repo has 5 commits", "only one commit", "squashed to one
commit") and tells the agent to measure it now or drop the claim.

Branch and PR size ("only one commit ahead of main") is not a repo-history
claim and passes. The hook never makes a network call; it only matches text.

Code fences, inline code and URLs are ignored, and so is a match on a ">" quote
line. Replies under 8 words are skipped. Markers: state/stop-repo-state-claim/.
Fails open on anything unexpected. STOP_REPO_STATE_CHECK_OFF=1 disables it.
Tests: tests/test_stop_repo_state_claim.py.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-repo-state-claim"
MIN_WORDS = 8

_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
_PATTERNS = [
    re.compile(r"\bfresh\s+(?:one|single|1)-commit\s+repo\b", re.I),
    re.compile(r"\b(?:one|single|\d+)-commit\s+(?:repo|history)\b", re.I),
    re.compile(r"\brepo\s+has\s+" + _NUM + r"\s+commits?\b", re.I),
    re.compile(r"\bonly\s+(?:one|\d+)\s+commits?\b"
               r"(?!\s+(?:ahead|behind|on\s+(?:the|this)\s+branch))", re.I),
    re.compile(r"\b(?:repo|repository|history)\b[^.\n]{0,30}\bonly\s+(?:one|\d+)\s+commits?\b", re.I),
    re.compile(r"\bsquashed\s+to\s+one\s+commit\b", re.I),
]

MESSAGE = (
    "You stated a repo's commit count or freshness. That goes stale. Measure it now "
    "(`git ls-remote`, `gh api repos/<owner>/<repo>/commits --jq length`, or "
    "`git -C <repo> rev-list --count origin/<branch>` after a fetch) and restate it "
    "with the measured number and when you measured it, or drop the claim."
)


def find_repo_state_claim(reply: str) -> str | None:
    """First repo commit-count or freshness snippet in the prose, or None."""
    text = stopturn.prose_only(reply)
    if len(stopturn.WORD.findall(text)) < MIN_WORDS:
        return None
    best = None
    for rx in _PATTERNS:
        for m in rx.finditer(text):
            if stopturn.quoted_line(text, m.start()):
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), m.end())
            break
    if best is None:
        return None
    return re.sub(r"\s+", " ", text[best[0]:best[1]]).strip()


def build_reason(snippet: str) -> str:
    return f'repo state check: the reply states "{snippet}". ' + MESSAGE


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("STOP_REPO_STATE_CHECK_OFF") == "1" or not isinstance(payload, dict):
            return 0
        reply, _user, turn_key = stopturn.read_turn(payload.get("transcript_path") or "")
        if not reply:
            return 0
        snippet = find_repo_state_claim(reply)
        if not snippet:
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        print(stopturn.block(build_reason(snippet)))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
