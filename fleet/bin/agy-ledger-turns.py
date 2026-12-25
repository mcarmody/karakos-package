#!/usr/bin/env python3
"""agy-ledger-turns.py: turn agy's running totals in the cost ledger into per-turn rows.

Until 2026-12-22 agy-stream-adapter.py posted agy's usage block as it stood. That block is a running
total for the conversation, so a 17-turn conversation was counted 17 times over. The adapter now posts
each turn's own tokens and marks the row with a `_d` request-id suffix. This script repairs the older rows:
within one conversation each running total becomes its difference from the one before, and the row is
priced again on those tokens (which also puts gemini-helium rows on Helium's own rate).

Converted request ids and the running total each one held are kept in the table `agy_turn_rows`, so a second run changes nothing and a late
row from an adapter that was still running the old code is picked up. A database backup is written first.

Run once on each host that holds the ledger, right after a cost-ledger-sync:
  agy-ledger-turns.py --dry-run
  agy-ledger-turns.py

  --db PATH    ledger file (default: this host's cost ledger)
  --dry-run    report what would change; change nothing
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))
import cost_ledger  # noqa: E402

RID_RE = re.compile(r"^agy_.+_\d+(?:_\d+)?(_d)?$")
KEYS = ("input_tokens", "output_tokens", "cache_read_tokens")


def plan(con: sqlite3.Connection) -> list[dict]:
    """Every unconverted running-total row with its own tokens and cost, oldest first per conversation."""
    has_table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agy_turn_rows'").fetchone()
    done = {r["request_id"]: {k: r[k] for k in KEYS}
            for r in con.execute("SELECT * FROM agy_turn_rows")} if has_table else {}
    convs: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in con.execute("SELECT id, request_id, ts, session_id, model, cost_usd, " + ", ".join(KEYS)
                         + " FROM cost_ledger WHERE request_id LIKE 'agy\\_%' ESCAPE '\\' ORDER BY ts, id"):
        if RID_RE.match(r["request_id"]) and r["session_id"]:
            convs[r["session_id"]].append(r)
    out = []
    for rows in convs.values():
        total = {k: 0 for k in KEYS}
        for r in rows:
            now = {k: r[k] or 0 for k in KEYS}
            if r["request_id"] in done:
                total = done[r["request_id"]]
                continue
            if r["request_id"].endswith("_d"):  # posted as this turn's own tokens
                total = {k: total[k] + now[k] for k in KEYS}
                continue
            restarted = any(now[k] < total[k] for k in KEYS)
            own = now if restarted else {k: now[k] - total[k] for k in KEYS}
            total = now
            cost = cost_ledger.gemini_cost_usd(r["model"], on=r["ts"][:10], **own)
            # A model with no Gemini rate (agy-sonnet) was posted at 0 and stays there.
            out.append({"id": r["id"], "request_id": r["request_id"], "old_cost": r["cost_usd"] or 0.0,
                        "cost_usd": round(cost, 6), **own, **{f"total_{k}": now[k] for k in KEYS}})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", type=Path, default=None, help="ledger file (default: this host's cost ledger)")
    ap.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    args = ap.parse_args(argv)

    db = args.db or cost_ledger.db_path()
    if not db.exists():
        print(f"agy-ledger-turns: no ledger at {db}; nothing to do")
        return 0
    con = sqlite3.connect(str(db), timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        if args.dry_run:
            rows = plan(con)
        else:
            if plan(con):
                backup = db.with_name(f"{db.name}.before-agy-turns-{datetime.now():%Y%m%d-%H%M%S}")
                with sqlite3.connect(str(backup)) as dst:
                    con.backup(dst)
                dst.close()
                print(f"backup: {backup}")
            con.execute("BEGIN IMMEDIATE")  # plan again under the write lock: the receiver keeps inserting
            con.execute("CREATE TABLE IF NOT EXISTS agy_turn_rows (request_id TEXT PRIMARY KEY,"
                        " input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER)")
            rows = plan(con)
            con.executemany("UPDATE cost_ledger SET input_tokens=:input_tokens, output_tokens=:output_tokens,"
                            " cache_read_tokens=:cache_read_tokens, cost_usd=:cost_usd WHERE id=:id", rows)
            con.executemany("INSERT INTO agy_turn_rows VALUES (:request_id, :total_input_tokens,"
                            " :total_output_tokens, :total_cache_read_tokens)", rows)
            con.execute("COMMIT")
        before, after = sum(r["old_cost"] for r in rows), sum(r["cost_usd"] for r in rows)
        print(f"{'dry-run: would convert' if args.dry_run else 'converted'} {len(rows)} row(s) in {db}:"
              f" ${before:.2f} -> ${after:.2f}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
