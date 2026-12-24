#!/usr/bin/env python3
"""pr_title_pin.py - restore a PR title the spec pinned verbatim.

NIENNA N-2026-10-29-192: a build was told "PR title `mathom m1-3: ...`", then
"fixed" the title to `mathom-m1-3: ...`. The prompt rule alone did not hold, so
the build runner now checks after the session.

NIENNA N-2026-11-10-149: a revision build retitled PR #114 with its task id.
invoke-build.sh reads an iter-N PR's title before the session and passes it as
PR_TITLE_KEEP; with no spec pin, that title is restored. A spec pin wins.

    pinned_title(spec) -> str | None
    target_title(spec, keep) -> str | None
    CLI: [PR_TITLE_KEEP=...] pr_title_pin.py PR_URL < spec   (exit 0 always; prints what it did)
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

_PIN = re.compile(r"PR title(?:\s+is)?\s*:?\s*`([^`\n]+)`", re.I)


def pinned_title(spec: str) -> str | None:
    m = _PIN.search(spec or "")
    return m.group(1).strip() if m else None


def target_title(spec: str, keep: str | None = None) -> str | None:
    """The title the PR must carry: the spec's pin, else the pre-session title."""
    return pinned_title(spec) or ((keep or "").strip() or None)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return 0
    pin = target_title(sys.stdin.read(), os.environ.get("PR_TITLE_KEEP"))
    if not pin:
        return 0
    url = argv[1]
    try:
        cur = subprocess.run(["gh", "pr", "view", url, "--json", "title", "--jq", ".title"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        if cur and cur != pin:
            subprocess.run(["gh", "pr", "edit", url, "--title", pin], capture_output=True, timeout=60)
            print(f"restored PR title (was: {cur})")
    except Exception as e:  # never block a build result
        print(f"pr_title_pin skipped: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
