#!/usr/bin/env python3
"""weekly-usage-pct.py — print the current 7-day (all models) usage percentage.

One number to stdout, nothing else, exit 0. Same source and same
seven_day.utilization field as usage-report.py / herald-usage-marker-check.py
(the Claude OAuth usage endpoint) — factored out so a cron script can gate on
it without re-fetching or re-parsing the endpoint itself.

Fails LOUD but does not decide anything: on any error, prints the error to
stderr and exits 1. Callers must fail OPEN on a non-zero exit (proceed as if
under threshold) rather than blocking real work on a transient API hiccup —
see the caller in cc-game-nightly.sh for that pattern.

Intended use: gate overnight crons on this number at a threshold.

--json prints {"pct": <same value the default form prints, as a float>,
"raw": <the endpoint's own seven_day.utilization, unrounded>, "resets_at":
<the endpoint's seven_day.resets_at, ISO 8601>, "limits": <the endpoint's
own "limits" array, unmodified>, "seven_day_breakdown": <ditto>} instead.
Added for bin/usage-token-sample.py, which pairs the reset timestamp with
token counts to detect a weekly reset independent of the pct itself
dropping, and records `limits`/`seven_day_breakdown` verbatim for later use
(per-model-family percentages via `limits`' "weekly_scoped" entries, and a
live quantification of the claude.ai-chat blind spot via
`seven_day_breakdown`'s "chat"/"cowork" rows, when the endpoint populates
them for this account).

seven_day.utilization is already a plain float (matching `limits`'
"weekly_all" entry) and resets_at is a fixed
instant (the next weekly reset), not a rolling window, but resets_at
JITTERS by tens of milliseconds between calls a few seconds apart (same
instant, encoding noise), so a consumer comparing two `resets_at` strings
for equality needs a tolerance, not a strict compare. `raw` may read
identically to `pct` today; it's kept distinct in case the endpoint ever
returns sub-point precision. seven_day_sonnet/seven_day_opus were null for
this account when probed (no per-model breakdown available yet there).
"five_hour" ({"utilization", "resets_at"}, each null when absent) is the endpoint's
five_hour object, added for lib/model_budget.py (the queue's model budget preflight).
The default plain-number form is unchanged (byte-identical) since
cc-game-nightly.sh parses it.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CREDS_FILE = Path.home() / ".claude" / ".credentials.json"


def build_json(data: dict, pct) -> dict:
    """The --json payload from the endpoint's response; `pct` is seven_day.utilization."""
    seven_day = data.get("seven_day") or {}
    five_hour = data.get("five_hour") or {}
    return {
        "pct": pct, "raw": pct, "resets_at": seven_day.get("resets_at"),
        "limits": data.get("limits"),
        "seven_day_breakdown": data.get("seven_day_breakdown"),
        "five_hour": {"utilization": five_hour.get("utilization"),
                      "resets_at": five_hour.get("resets_at")},
    }


# Two attempts plus the pause must fit the tightest caller: lib/lembas.py and
# bin/usage-token-sample.py kill this script after 20 s. 8 + 2 + 8 = 18.
ATTEMPT_TIMEOUT_S = 8
RETRY_SLEEP_S = 2.0


def fetch_usage(req) -> dict:
    """GET the usage endpoint, retried once on any failure except an HTTP error.

    The desktop's WSL2 NAT stalls about 1% of outbound flows for a few seconds
    (taskboard 19c3b163), seen here as handshake and read timeouts; a fresh
    connection gets through. The call is a read, so a retry is always safe."""
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=ATTEMPT_TIMEOUT_S) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError:
            raise
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(RETRY_SLEEP_S)
    raise AssertionError("unreachable")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true",
                         help="print {pct, raw, resets_at} instead of a bare number")
    args = parser.parse_args(argv)
    try:
        token = json.loads(CREDS_FILE.read_text())["claudeAiOauth"]["accessToken"]
    except (OSError, KeyError, json.JSONDecodeError) as e:
        print(f"weekly-usage-pct: cannot read OAuth token: {e}", file=sys.stderr)
        return 1
    req = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={"Accept": "application/json",
                 "Authorization": f"Bearer {token}",
                 "anthropic-beta": "oauth-2025-04-20"})
    try:
        data = fetch_usage(req)
    except Exception as e:  # noqa: BLE001
        print(f"weekly-usage-pct: usage endpoint failed: {e}", file=sys.stderr)
        return 1

    seven_day = data.get("seven_day") or {}
    pct = seven_day.get("utilization")
    if pct is None:
        print("weekly-usage-pct: seven_day.utilization missing from response", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(build_json(data, pct)))
        return 0

    print(f"{pct:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
