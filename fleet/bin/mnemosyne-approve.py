#!/usr/bin/env python3
"""
mnemosyne-approve — Approve a Daimon-targeted pattern pending review.

Usage: mnemosyne-approve <pattern_id>

Validates:
  1. Pattern exists
  2. agent = 'daimon'
  3. status = 'pending_review'

On success: UPDATE status='active', print confirmation, exit 0.
On failure: print error, exit 1.
"""

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

EPISODES_DB = Path("/var/lib/mnemosyne/episodes.db")


def main():
    if len(sys.argv) != 2:
        print("Usage: mnemosyne-approve <pattern_id>", file=sys.stderr)
        sys.exit(1)

    pattern_id = sys.argv[1].strip()
    if not pattern_id:
        print("ERROR: pattern_id is required", file=sys.stderr)
        sys.exit(1)

    if not EPISODES_DB.exists():
        print(f"ERROR: database not found at {EPISODES_DB}", file=sys.stderr)
        sys.exit(1)

    conn = sqlite3.connect(str(EPISODES_DB))
    conn.row_factory = sqlite3.Row

    try:
        # Step 1: fetch row
        row = conn.execute(
            "SELECT id, pattern, agent, status FROM patterns WHERE id = ?",
            (pattern_id,)
        ).fetchone()

        if row is None:
            print(f"ERROR: Pattern not found: {pattern_id}", file=sys.stderr)
            sys.exit(1)

        # Step 2: validate agent
        if row["agent"] != "daimon":
            print(
                f"ERROR: Pattern {pattern_id} has agent='{row['agent']}', expected 'daimon'. "
                "Only Daimon-targeted patterns require approval.",
                file=sys.stderr
            )
            sys.exit(1)

        # Step 3: validate status
        if row["status"] != "pending_review":
            print(
                f"ERROR: Pattern {pattern_id} has status='{row['status']}', expected 'pending_review'. "
                "Already active, or not in the review queue.",
                file=sys.stderr
            )
            sys.exit(1)

        # Step 4: activate
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE patterns SET status = 'active', last_reinforced = ? WHERE id = ?",
            (now_iso, pattern_id)
        )
        conn.commit()

        pattern_preview = row["pattern"][:80]
        print(f"Activated daimon pattern: {pattern_preview}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
