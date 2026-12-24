#!/usr/bin/env python3
"""Reap consolidation and dedup runs that went silent mid-stream.

Mnemosyne's 2026-09-06 digest flagged the 09-04 run: it hit two
`Claude call timed out` retries, recovered, then simply stopped at episode
74/93 — no completion line, no error, no crash signature. It sat at
`status='running'` for two days and 19 episodes were never processed. Its
words: "there is no mechanism that currently notices a consolidation run going
silent mid-stream."

It was worse than the digest knew. Checking the table found **9** stuck runs
against 202 completed, the oldest from **2026-03-15** — six months of the same
silent failure, invisible because a row that says `running` looks like work in
progress rather than a corpse.

What this does: marks any run still `running` past a threshold as `failed`, so
(a) the count of genuinely-running runs is meaningful, and (b) anything that
reports on run health stops averaging in six months of ghosts. It deliberately
does NOT reprocess the missed episodes — those are still marked unconsolidated
and the next consolidation pass picks them up on its own. Reaping a status is
safe; re-running an LLM pass over old episodes at 4am is not, and is not this
script's business.

Since 2026-09-23 it reaps `dedup_runs` too (review 2026-09-23 #31, appendix
A14). The 09-20 weekly dedup died at "Claude call timed out" with no FAILED
line and no alert, and its row sat at `running`, the same kind of
corpse. dedup_runs has no NOT NULL status, so only rows literally 'running'
are touched. A reaped dedup run is marked failed; its unmerged clusters are
simply found again next week.

Exit 0 always: this is a janitor, and a janitor that fails a health check for
finding dirt is a bad janitor. It prints what it reaped so cron mail carries it.
"""

import argparse
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

DB_PATH = Path("/var/lib/mnemosyne/episodes.db")
# A real run takes minutes. 6 hours is far past any plausible slow night and
# still well inside the daily cadence, so a run reaped here cannot be one that
# is merely slow.
DEFAULT_STALE_HOURS = 6


# (table, label for output, what happens to the work the dead run skipped)
TABLES = [
    ("consolidation_runs", "consolidation",
     "Their unconsolidated episodes remain unconsolidated and the next pass will pick them up."),
    ("dedup_runs", "dedup",
     "Their unmerged clusters are found again by the next weekly dedup."),
]


def reap_table(conn, table, label, note, cutoff, args):
    try:
        rows = conn.execute(
            f"SELECT id, started_at FROM {table} "
            "WHERE status = 'running' AND started_at < ? ORDER BY started_at",
            (cutoff,),
        ).fetchall()
    except sqlite3.OperationalError as e:   # table absent on this DB
        print(f"reap: {table} unreadable ({e}) — skipped")
        return
    if not rows:
        print(f"reap: no stuck {label} runs")
        return

    print(f"reap: {len(rows)} {label} run(s) stuck past {args.hours}h:")
    for run_id, started in rows:
        print(f"  {started[:19]}  {run_id}")
    if args.dry_run:
        print("reap: --dry-run, nothing written")
        return

    conn.executemany(
        f"UPDATE {table} SET status = 'failed' WHERE id = ?",
        [(r[0],) for r in rows],
    )
    conn.commit()
    print(f"reap: marked {len(rows)} {label} run(s) failed. {note}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=DEFAULT_STALE_HOURS,
                    help=f"age past which a running row is a corpse (default {DEFAULT_STALE_HOURS})")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=str(DB_PATH))
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"reap: {db} not present on this host — nothing to do")
        return 0

    cutoff = (datetime.now(timezone.utc) - timedelta(hours=args.hours)).isoformat()
    conn = sqlite3.connect(str(db), timeout=30)
    try:
        for table, label, note in TABLES:
            reap_table(conn, table, label, note, cutoff, args)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
