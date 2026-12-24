#!/bin/bash
# commitment.sh — manage the Amos commitment queue
#
# Usage:
#   commitment.sh list                     — show open commitments
#   commitment.sh complete <id>            — mark a commitment done
#   commitment.sh cancel <id> <reason>     — cancel a commitment
#   commitment.sh add <action> [deadline]  — manually add a commitment
#   commitment.sh compact                  — compact the JSONL file

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

COMMITMENTS_FILE="$KARAKOS_HOME/commitments.jsonl"

now_iso() {
    TZ=America/Los_Angeles date -Iseconds
}

now_ms() {
    # millisecond timestamp
    python3 -c "import time; print(int(time.time() * 1000))"
}

resolve_deadline() {
    local raw="${1:-2h}"
    python3 -c "
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
PT = ZoneInfo('America/Los_Angeles')
now = datetime.now(PT)
raw = '$raw'
if raw.endswith('h'):
    hours = int(raw[:-1])
    print((now + timedelta(hours=hours)).isoformat())
elif raw == 'tomorrow':
    print((now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0).isoformat())
elif raw == 'eod':
    target = now.replace(hour=23, minute=0, second=0, microsecond=0)
    if now.hour >= 23:
        target += timedelta(days=1)
    print(target.isoformat())
else:
    print((now + timedelta(hours=2)).isoformat())
"
}

ensure_file() {
    if [ ! -f "$COMMITMENTS_FILE" ]; then
        touch "$COMMITMENTS_FILE"
    fi
}

cmd_list() {
    if [ ! -f "$COMMITMENTS_FILE" ] || [ ! -s "$COMMITMENTS_FILE" ]; then
        echo "No commitments."
        return 0
    fi

    python3 -c "
import json, sys
from datetime import datetime
from zoneinfo import ZoneInfo

PT = ZoneInfo('America/Los_Angeles')
now = datetime.now(PT)

open_commits = {}
with open('$COMMITMENTS_FILE') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        eid = ev.get('id', '')
        event = ev.get('event', '')
        if event == 'commit':
            open_commits[eid] = ev
        elif event in ('complete', 'cancel'):
            open_commits.pop(eid, None)

if not open_commits:
    print('No open commitments.')
    sys.exit(0)

print(f'{len(open_commits)} open commitment(s):')
print()
for cid, c in sorted(open_commits.items(), key=lambda x: x[1].get('deadline', '')):
    deadline = c.get('deadline', 'unknown')
    try:
        dl = datetime.fromisoformat(deadline)
        if dl.tzinfo is None:
            dl = dl.replace(tzinfo=PT)
        diff = dl - now
        hours = diff.total_seconds() / 3600
        if hours < 0:
            time_str = f'OVERDUE by {abs(hours):.1f}h'
        elif hours < 1:
            time_str = f'due in {diff.total_seconds()/60:.0f}m'
        else:
            time_str = f'due in {hours:.1f}h'
    except Exception:
        time_str = f'deadline: {deadline}'
    source = c.get('source', '?')
    ctx = c.get('context', '')
    ctx_str = f' ({ctx})' if ctx else ''
    print(f'  [{cid}] {c.get(\"action\", \"?\")}{ctx_str}')
    print(f'    {time_str} | source: {source}')
    print()
"
}

cmd_complete() {
    local id="$1"
    ensure_file

    # Check if ID exists in open commitments
    local found
    found=$(python3 -c "
import json, sys
target = sys.argv[1]
open_commits = {}
with open(sys.argv[2]) as f:
    for line in f:
        line = line.strip()
        if not line: continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError: continue
        eid = ev.get('id', '')
        event = ev.get('event', '')
        if event == 'commit': open_commits[eid] = True
        elif event in ('complete', 'cancel'): open_commits.pop(eid, None)
print('yes' if target in open_commits else 'no')
" "$id" "$COMMITMENTS_FILE" 2>/dev/null || echo "no")

    if [ "$found" = "no" ]; then
        echo "Warning: no open commitment with ID '$id'" >&2
    fi

    # Append complete event (idempotent)
    local ts
    ts=$(now_iso)
    printf '{"ts":"%s","id":"%s","event":"complete"}\n' "$ts" "$id" >> "$COMMITMENTS_FILE"
    echo "Completed: $id"
}

cmd_cancel() {
    local id="$1"
    local reason="${2:-no reason given}"
    ensure_file

    # Check if ID exists
    local found
    found=$(python3 -c "
import json, sys
target = sys.argv[1]
open_commits = {}
with open(sys.argv[2]) as f:
    for line in f:
        line = line.strip()
        if not line: continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError: continue
        eid = ev.get('id', '')
        event = ev.get('event', '')
        if event == 'commit': open_commits[eid] = True
        elif event in ('complete', 'cancel'): open_commits.pop(eid, None)
print('yes' if target in open_commits else 'no')
" "$id" "$COMMITMENTS_FILE" 2>/dev/null || echo "no")

    if [ "$found" = "no" ]; then
        echo "Warning: no open commitment with ID '$id'" >&2
    fi

    local ts
    ts=$(now_iso)
    python3 -c "
import json, sys
ts, cid, reason, path = sys.argv[1:5]
ev = {'ts': ts, 'id': cid, 'event': 'cancel', 'reason': reason}
with open(path, 'a') as f:
    f.write(json.dumps(ev) + '\n')
" "$ts" "$id" "$reason" "$COMMITMENTS_FILE"
    echo "Cancelled: $id ($reason)"
}

cmd_add() {
    local action="$1"
    local deadline="${2:-2h}"
    ensure_file

    local ts
    ts=$(now_iso)
    local ms
    ms=$(now_ms)
    local id="cmt_${ms}_0"
    local deadline_iso
    deadline_iso=$(resolve_deadline "$deadline")

    python3 -c "
import json, sys
ts, cid, action, deadline_iso, path = sys.argv[1:6]
ev = {
    'ts': ts,
    'id': cid,
    'event': 'commit',
    'action': action,
    'source': 'self',
    'deadline': deadline_iso,
    'context': 'manually added via commitment.sh',
}
with open(path, 'a') as f:
    f.write(json.dumps(ev) + '\n')
" "$ts" "$id" "$action" "$deadline_iso" "$COMMITMENTS_FILE"
    echo "Added: $id — $action (deadline: $deadline_iso)"
}

cmd_compact() {
    if [ ! -f "$COMMITMENTS_FILE" ]; then
        echo "No commitments file to compact."
        return 0
    fi

    local line_count
    line_count=$(wc -l < "$COMMITMENTS_FILE")
    echo "Current file: $line_count lines"

    python3 -c "
import json, os, sys

commitments_file = '$COMMITMENTS_FILE'
tmp_file = commitments_file + '.tmp'
backup_file = commitments_file + '.1'

# Read all events, reconstruct open set
open_commits = {}
with open(commitments_file) as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        eid = ev.get('id', '')
        event = ev.get('event', '')
        if event == 'commit':
            open_commits[eid] = ev
        elif event in ('complete', 'cancel'):
            open_commits.pop(eid, None)

# Write open commits to temp file
with open(tmp_file, 'w') as f:
    for ev in open_commits.values():
        f.write(json.dumps(ev) + '\n')

# Atomic rotation
if os.path.exists(backup_file):
    os.remove(backup_file)
os.rename(commitments_file, backup_file)
os.rename(tmp_file, commitments_file)

print(f'Compacted: {open_commits.__len__()} open commitments preserved')
print(f'Backup: {backup_file}')
"
}

# --- Main ---

case "${1:-}" in
    list)
        cmd_list
        ;;
    complete)
        if [ -z "${2:-}" ]; then
            echo "Usage: commitment.sh complete <id>" >&2
            exit 1
        fi
        cmd_complete "$2"
        ;;
    cancel)
        if [ -z "${2:-}" ]; then
            echo "Usage: commitment.sh cancel <id> <reason>" >&2
            exit 1
        fi
        cmd_cancel "$2" "${3:-no reason given}"
        ;;
    add)
        if [ -z "${2:-}" ]; then
            echo "Usage: commitment.sh add <action> [deadline]" >&2
            exit 1
        fi
        cmd_add "$2" "${3:-2h}"
        ;;
    compact)
        cmd_compact
        ;;
    *)
        echo "Usage: commitment.sh {list|complete|cancel|add|compact}" >&2
        echo "" >&2
        echo "  list                     — show open commitments" >&2
        echo "  complete <id>            — mark a commitment done" >&2
        echo "  cancel <id> <reason>     — cancel a commitment" >&2
        echo "  add <action> [deadline]  — manually add a commitment" >&2
        echo "  compact                  — compact the JSONL file" >&2
        exit 1
        ;;
esac
