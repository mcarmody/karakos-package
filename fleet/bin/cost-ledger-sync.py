#!/usr/bin/env python3
"""cost-ledger-sync: merge recent cost-ledger rows between the desktop and the Pi.

CRICKHOLLOW P4 wave 2: the OTLP cost receiver moved to the desktop, but
sessions that started before the move still export to the Pi. Both hosts write
their own ~/.karakos/data/cost-ledger.db. Rows are keyed by the unique request_id and
cost_ledger.insert_rows skips duplicates, so merging is a set difference both ways.

Cron (desktop, */5): pulls rows from the Pi that the desktop lacks and pushes rows the
Pi lacks. Prints one line. Exit 1 on an ssh or JSON failure (cron then skips the
heartbeat touch).

Usage: cost-ledger-sync.py [--hours 6] [--remote pi] [--dry-run]
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent / "lib"))
import cost_ledger  # noqa: E402

COLS = ("request_id", "ts", "host", "agent", "session_id", "model", "input_tokens",
        "output_tokens", "cache_read_tokens", "cache_write_tokens", "cost_usd", "effort")
# Rows are read with SELECT * and cut to COLS, so a ledger that predates a column
# (effort, PR 2297) still syncs; insert_rows fills a missing effort with NULL.

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]

# Runs on the remote host: read-only dump of rows since argv[1], as a JSON list.
REMOTE_DUMP = """\
import json, os, sqlite3, sys
p = os.path.expanduser("~/.karakos/data/cost-ledger.db")
if not os.path.exists(p):
    print("[]")
    raise SystemExit(0)
conn = sqlite3.connect("file:%s?mode=ro" % p, uri=True, timeout=5)
conn.row_factory = sqlite3.Row
cols = set(__COLS__)
rows = [{k: r[k] for k in r.keys() if k in cols} for r in conn.execute(
    "SELECT * FROM cost_ledger WHERE ts >= ?", (sys.argv[1],))]
print(json.dumps(rows))
""".replace("__COLS__", repr(COLS))


def _ssh(remote, *argv):
    return ["ssh", *SSH_OPTS, remote, *argv]


def local_rows(since):
    conn = cost_ledger.connect_ro()
    if conn is None:
        return []
    try:
        cur = conn.execute("SELECT * FROM cost_ledger WHERE ts >= ?", (since,))
        return [{k: r[k] for k in r.keys() if k in COLS} for r in cur.fetchall()]
    finally:
        conn.close()


def remote_rows(remote, since):
    cmd = _ssh(remote, "python3", "-", shlex.quote(since))
    p = subprocess.run(cmd, input=REMOTE_DUMP, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"ssh exit {p.returncode}: {p.stderr.strip()}")
    return json.loads(p.stdout)


def remote_insert_program(rows):
    return ("import json,sys,os\n"
            "sys.path.insert(0, os.path.expanduser('~/.karakos/workspace/core/lib'))\n"
            "import cost_ledger\n"
            "rows = json.loads(" + repr(json.dumps(rows)) + ")\n"
            "c = cost_ledger.connect()\n"
            "print(cost_ledger.insert_rows(c, rows))\n")


def push_remote(remote, rows):
    cmd = _ssh(remote, "python3", "-")
    p = subprocess.run(cmd, input=remote_insert_program(rows), capture_output=True,
                       text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"ssh exit {p.returncode}: {p.stderr.strip()}")
    return int(p.stdout.strip())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Merge cost-ledger rows between the desktop and the Pi.")
    ap.add_argument("--hours", type=float, default=6.0, help="window of ts to merge (default 6)")
    ap.add_argument("--remote", default="pi", help="ssh host for the Pi ledger (default pi)")
    ap.add_argument("--dry-run", action="store_true", help="read both sides, change nothing")
    a = ap.parse_args(argv)

    since = (datetime.now(timezone.utc) - timedelta(hours=a.hours)).strftime("%Y-%m-%d %H:%M:%S")

    try:
        local = local_rows(since)
    except Exception as e:  # noqa: BLE001
        print(f"cost-ledger-sync: local failed: {e}", file=sys.stderr)
        return 1
    try:
        remote = remote_rows(a.remote, since)
    except Exception as e:  # noqa: BLE001
        print(f"cost-ledger-sync: remote failed: {e}", file=sys.stderr)
        return 1

    local_ids = {r["request_id"] for r in local}
    remote_ids = {r["request_id"] for r in remote}
    to_local = [r for r in remote if r["request_id"] not in local_ids]
    to_remote = [r for r in local if r["request_id"] not in remote_ids]

    pulled = len(to_local)
    pushed = len(to_remote)
    if not a.dry_run:
        try:
            pulled = cost_ledger.insert_rows(cost_ledger.connect(), to_local) if to_local else 0
        except Exception as e:  # noqa: BLE001
            print(f"cost-ledger-sync: local failed: {e}", file=sys.stderr)
            return 1
        if to_remote:
            try:
                pushed = push_remote(a.remote, to_remote)
            except Exception as e:  # noqa: BLE001
                print(f"cost-ledger-sync: remote failed: {e}", file=sys.stderr)
                return 1
        else:
            pushed = 0

    suffix = " (dry-run)" if a.dry_run else ""
    print(f"cost-ledger-sync: since {since} pulled {pulled} pushed {pushed}{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
