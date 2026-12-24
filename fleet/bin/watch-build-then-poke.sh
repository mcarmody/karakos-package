#!/usr/bin/env bash
# watch-build-then-poke.sh — poll one build_queue row until it leaves
# pending/in-flight, then poke Amos with the outcome so he can finish the
# hand-off (review/merge/deploy, and any promised notification).
#
# Usage: watch-build-then-poke.sh <queue-id> [note-for-amos]
# Run detached so it survives supervisor restarts, and only after the add
# returned an id:
#   systemd-run --user --unit="watch-build-${QID#build-}" \
#       "$HOME/.karakos/workspace/bin/watch-build-then-poke.sh" "$QID" "$NOTE"
#
# Outcomes (each pokes Amos exactly once):
#   exit 0  row reached a non-pending/in-flight status (review/merged/failed/…)
#   exit 1  row stayed pending/in-flight for MAX_POLLS polls AFTER it appeared
#   exit 2  row never appeared in the queue within the not-found grace
#   exit 3  the queue could not be read for UNREACHABLE_POLLS polls in a row
#   exit 64 bad queue id
#
# History: watchers once ran for hours on empty reads and timed out,
# although every row had existed all along and reached
# review/failed within the hour. The script then read only the desktop's
# local build_queue.db, which the Pi's dispatcher never writes.
# Two defects let that stay silent for hours, and
# both are fixed here:
#   1. "row not found" and "query failed" were folded into "pending" (`|| true`
#      plus a `pending|in-flight|""` case). Now each is counted separately:
#      not-found gets a short grace and a distinct poke, and read failures get
#      their own cap and message.
#   2. The read was local-first, so a stale local row (the 2026-09-09
#      split-brain left dozens) would shadow the Pi's real one. Off the Pi,
#      the Pi's queue is now the only one read.
# The 6h budget now starts when the row is first seen, not at launch.
# NB: build_queue.created_at is UTC (sqlite CURRENT_TIMESTAMP). It is not
# local time. Misreading it made those rows look 7h younger than the watchers.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/hosts.sh"

QID="${1:?usage: watch-build-then-poke.sh <queue-id> [note]}"
NOTE="${2:-}"
# The id is spliced into SQL, and on the remote path into a shell string, so
# only the characters build ids actually use (build-<epoch>-<hex>) get through.
if ! [[ "$QID" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "watch-build-then-poke: refusing queue id '$QID' (want [A-Za-z0-9_-]+)" >&2
    exit 64
fi

WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB="$WS/data/build_queue.db"
POKE="$WS/bin/poke-amos.sh"
INTERVAL="${WATCH_BUILD_INTERVAL:-60}"
MAX_POLLS="${WATCH_BUILD_MAX_POLLS:-360}"                # 6h, counted from first seen
NOTFOUND_POLLS="${WATCH_BUILD_NOTFOUND_POLLS:-15}"       # 15 min for the row to appear
UNREACHABLE_POLLS="${WATCH_BUILD_UNREACHABLE_POLLS:-60}" # 1h of consecutive read failures

# Which queue is authoritative: the Pi's (data/shards.json queue_access; the
# dispatcher, herald-relay, polls the Pi's file). On the Pi read locally,
# everywhere else read the Pi over ssh, never the local copy.
# WATCH_BUILD_REMOTE overrides: "" = local file, anything else = ssh alias.
QUEUE_HOST_NODENAME="${BUILD_QUEUE_HOST_NODENAME:-$(karakos_host_name pi)}"
if [ "${WATCH_BUILD_REMOTE+set}" = set ]; then
    REMOTE="$WATCH_BUILD_REMOTE"
elif [ "$(uname -n)" = "$QUEUE_HOST_NODENAME" ]; then
    REMOTE=""
else
    REMOTE="pi"
fi
REMOTE_DB='~/.karakos/workspace/data/build_queue.db'
WHERE="${REMOTE:-local}"

# One query for status and PR. pr_url is sometimes NULL when pr_number is set
# (e.g. a row with only the number), so build the URL from repo + number then.
SQL="SELECT status || '|' || COALESCE(pr_url, CASE WHEN pr_number IS NOT NULL THEN 'https://github.com/' || COALESCE(repo, '?') || '/pull/' || pr_number END, 'none') FROM build_queue WHERE id = '$QID'"

# Prints the row ("status|pr", or nothing if there is no such row). Returns
# non-zero only when the queue could not be read at all.
q() {
    if [ -n "$REMOTE" ]; then
        ssh -o BatchMode=yes -o ConnectTimeout=10 "$REMOTE" \
            "sqlite3 -readonly $REMOTE_DB \"$SQL\"" 2>/dev/null
    else
        sqlite3 -readonly "$DB" "$SQL" 2>/dev/null
    fi
}

poke() { "$POKE" --source build-queue "$1 $NOTE"; }
mins() { echo $(( $1 * INTERVAL / 60 )); }

seen=0 polls=0 notfound=0 fails=0 status=""
while :; do
    if out="$(q)"; then
        fails=0
        if [ -z "$out" ]; then
            if [ "$seen" -eq 0 ]; then
                notfound=$((notfound + 1))
                if [ "$notfound" -ge "$NOTFOUND_POLLS" ]; then
                    poke "Build $QID never appeared in the $WHERE build queue after $(mins "$notfound")m; watcher exiting without a result. Check the id and whether the add reached the Pi's queue."
                    exit 2
                fi
            else
                polls=$((polls + 1))   # row seen, then gone (deleted?); keep the budget running
            fi
        else
            seen=1
            status="${out%%|*}"
            pr="${out#*|}"
            case "$status" in
                pending|in-flight)
                    polls=$((polls + 1))
                    ;;
                *)
                    poke "Build $QID finished: status=$status, PR=${pr:-none}."
                    exit 0
                    ;;
            esac
        fi
    else
        fails=$((fails + 1))
        if [ "$fails" -ge "$UNREACHABLE_POLLS" ]; then
            poke "Build $QID: could not read the $WHERE build queue for $(mins "$fails")m straight (ssh/sqlite failing); watcher exiting, outcome unknown. Last status seen: ${status:-none}."
            exit 3
        fi
    fi
    if [ "$seen" -eq 1 ] && [ "$polls" -ge "$MAX_POLLS" ]; then
        poke "Build $QID still ${status:-unknown} after $(mins "$polls")m in the queue; watcher timing out."
        exit 1
    fi
    sleep "$INTERVAL"
done
