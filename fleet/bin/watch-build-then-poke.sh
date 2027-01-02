#!/usr/bin/env bash
# watch-build-then-poke.sh — poll one build_queue row until it leaves
# pending/in-flight, then poke Amos with the outcome so he can finish the
# hand-off (review/merge/deploy, and any promised notification).
#
# Usage: watch-build-then-poke.sh <queue-id> [note-for-amos]
#    or: watch-build-then-poke.sh <queue-id> [--reply-channel <id>] [--agent <shard>] [note]
# Run detached so it survives supervisor restarts, and only after the add
# returned an id:
#   systemd-run --user --unit="watch-build-${QID#build-}" \
#       --setenv=WATCH_BUILD_REPLY_CHANNEL=<channel id> \
#       "$HOME/.karakos/workspace/bin/watch-build-then-poke.sh" "$QID" "$NOTE"
# (leave the --setenv line out from the primary session; see skills/watch-work)
#
# Outcomes (each pokes Amos exactly once):
#   exit 0  row reached a non-pending/in-flight status (review/merged/failed/…)
#   exit 1  row stayed pending/in-flight for MAX_POLLS polls AFTER it appeared
#   exit 2  row never appeared in the queue within the not-found grace
#   exit 3  the queue could not be read for UNREACHABLE_POLLS polls in a row
#   exit 64 bad or empty queue id (pokes if there is a note)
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

QID="${1-}"
NOTE="${2:-}"
# "--reply-channel <id>" after the build id was once taken as the note, so the
# finish wake went to the wrong session (2026-12-30). Accept both flags. Any
# other word stays in the note: this runs detached, so refusing would lose the wake.
if [[ "$NOTE" == --* ]]; then
    shift; NOTE=""
    while [ $# -gt 0 ]; do
        case "$1:${2:+value}" in
            --reply-channel:value) WATCH_BUILD_REPLY_CHANNEL="$2"; shift 2 ;;
            --agent:value) WATCH_BUILD_AGENT="$2"; shift 2 ;;
            *) NOTE="${NOTE:+$NOTE }$1"; shift ;;
        esac
    done
fi
[ -n "$QID$NOTE" ] || { echo "usage: watch-build-then-poke.sh <queue-id> [note]" >&2; exit 64; }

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

# WATCH_BUILD_REPLY_CHANNEL: a channel id or name. Set it when a per-channel
# session (#mythos-engine and the like) queued the build: the poke then goes
# to that session and its reply posts there. Unset, the poke goes to the
# primary session, silently.
REPLY_CHANNEL="${WATCH_BUILD_REPLY_CHANNEL:-}"
# WATCH_BUILD_AGENT: the shard that queued the build (default amos). A reply
# channel alone does not choose the shard: on 2026-12-28 a wake meant for
# amos-shared went to amos, and both reviewed the same PR.
AGENT_NAME="${WATCH_BUILD_AGENT:-amos}"
poke() {
    if [ -n "$REPLY_CHANNEL" ]; then
        "$POKE" --agent "$AGENT_NAME" --source build-queue --reply-channel "$REPLY_CHANNEL" "$1 $NOTE"
    else
        "$POKE" --agent "$AGENT_NAME" --source build-queue "$1 $NOTE"
    fi
}
# The id is spliced into SQL, and on the remote path into a shell string, so
# only the characters build ids actually use (build-<epoch>-<hex>) get through.
# A bad or empty id still pokes: the watcher runs detached, so exiting quietly
# loses the note (2026-12-28: a LING-L6A watcher was armed with "").
if ! [[ "$QID" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "watch-build-then-poke: refusing queue id '$QID' (want [A-Za-z0-9_-]+)" >&2
    [ -z "$NOTE" ] || poke "Build watcher was armed with a bad queue id, so nothing is being watched. Find the build and arm it again."
    exit 64
fi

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
