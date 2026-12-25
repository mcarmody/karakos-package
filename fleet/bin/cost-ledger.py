#!/usr/bin/env python3
"""cost-ledger.py - report the household's Claude spend from the one cost ledger.

  bin/cost-ledger.py --since 2026-10-04T16:00 [--by agent|model|host]

--since is a UTC or offset-aware ISO timestamp (naive means UTC), or a relative
span like 24h / 7d. Prints dollars and % of the weekly limit (per-model weighted tokens).
Runs where the ledger file is (the Pi); elsewhere use `ssh pi`.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent / "lib"))
import cost_ledger  # noqa: E402


def parse_since(s: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    m = re.fullmatch(r"(\d+)([mhd])", s.strip())
    if m:
        n = int(m.group(1))
        dt = now - {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[m.group(2)]
    else:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def render(rows: list[dict], by: str) -> str:
    total = sum(r["cost_usd"] for r in rows)
    lines = [f"{by:<28} {'reqs':>7} {'USD':>10} {'% weekly':>9}"]
    for r in rows:
        lines.append(f"{str(r['key'])[:28]:<28} {r['requests']:>7} {r['cost_usd']:>10.2f} "
                     f"{r['pct']:>8.2f}%")
    lines.append(f"{'TOTAL':<28} {sum(r['requests'] for r in rows):>7} {total:>10.2f} "
                 f"{sum(r['pct'] for r in rows):>8.2f}%")
    lines.append(f"(percent = per-model weighted tokens; haiku and other at ${cost_ledger.USD_PER_PCT:g} per 1%)")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True)
    ap.add_argument("--by", choices=sorted(cost_ledger.GROUPS), default="agent")
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    since = parse_since(a.since)
    rows = cost_ledger.summarize(since, a.by, path=Path(a.db) if a.db else None)
    print(f"since {since} UTC")
    print(render(rows, a.by))
    return 0


if __name__ == "__main__":
    sys.exit(main())
