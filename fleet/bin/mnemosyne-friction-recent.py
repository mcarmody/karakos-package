#!/usr/bin/env python3
"""Print how many friction events in the given logs are recent.

"Recent" means inside the last 24h, or since the mtime of --since-file when
that is older: the friction job's window is "since the last successful cycle"
(its own P-G, 2026-09-13, marker = the newest friction-<date>.log), so a
skipped night must not let an event age out unread.

Used by invoke-mnemosyne.sh to skip the nightly friction job when there is
nothing to analyse (review 2026-09-23 #15). Usage:

    mnemosyne-friction-recent.py [--since-file LOG] data/friction-log.jsonl data/friction-log.jsonl.1

Missing files count as empty. A line whose timestamp cannot be read counts as
recent, so a malformed log makes the job run rather than skip. The sensor
stamps `ts` (UTC ISO, trailing Z); `bin/friction.sh` notes use `ts` too;
`timestamp` is accepted for older lines.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone


def count_recent(paths, hours=24.0, now=None, since=None):
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
    if since is not None and since < cutoff:
        cutoff = since
    n = 0
    for path in paths:
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        with fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    o = json.loads(line)
                    raw = str(o.get("ts") or o.get("timestamp"))
                    ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                except Exception:
                    n += 1
                    continue
                if ts >= cutoff:
                    n += 1
    return n


if __name__ == "__main__":
    args = sys.argv[1:]
    since = None
    if len(args) >= 2 and args[0] == "--since-file":
        marker = args[1]
        args = args[2:]
        if marker and os.path.exists(marker):
            since = datetime.fromtimestamp(os.path.getmtime(marker), timezone.utc)
    print(count_recent(args, since=since))
