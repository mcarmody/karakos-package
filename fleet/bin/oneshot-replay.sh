#!/bin/bash
# oneshot-replay.sh — Re-arm spooled oneshots after a reboot.
#
# schedule-oneshot.sh uses systemd-run --user transient timers, which live in
# /run and die on reboot. Every scheduled oneshot is spooled to
# data/oneshot-spool/<unit>.oneshot with its computed absolute fire time.
# This script (run @reboot via config/crontab.known-good):
#   - re-schedules entries whose deadline is still in the future
#   - fires missed-deadline entries immediately (staggered a few seconds apart),
#     UNLESS the deadline is more than ONESHOT_MAX_MISSED_SECS in the past
#     (default 48h): a stale fire is worse than no fire, so those entries are
#     NOT fired but moved to <spool>/stale/ and logged as STALE
#   - skips entries whose timer/service is already live (safe to re-run anytime)
#
# Usage: oneshot-replay.sh [--dry-run]
#   --dry-run — print decisions (SKIP/FIRE-NOW/STALE/RESCHEDULE), no systemd-run
#              and no files moved
#
# Env (mainly for tests):
#   ONESHOT_SPOOL_DIR — override spool directory
#   ONESHOT_MAX_MISSED_SECS — staleness cap for missed entries (default 172800)

set -uo pipefail

DRYRUN=0
[ "${1:-}" = "--dry-run" ] && DRYRUN=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"
SPOOL_DIR="${ONESHOT_SPOOL_DIR:-$WORKSPACE_DIR/data/oneshot-spool}"
MAX_MISSED="${ONESHOT_MAX_MISSED_SECS:-172800}"
[[ "$MAX_MISSED" =~ ^[0-9]+$ ]] || MAX_MISSED=172800

export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"

log() {
    echo "[$(date -Is)] $*"
}

[ -d "$SPOOL_DIR" ] || { log "No spool dir ($SPOOL_DIR); nothing to replay."; exit 0; }

# At boot the user manager may not be up yet when cron fires — wait for the bus.
if [ "$DRYRUN" != "1" ]; then
    # `is-system-running` exits 0 ONLY for state "running". A cold Pi boot often
    # settles into "degraded" (one failed user unit) or lingers in "starting" —
    # in both the bus is reachable and transient timers fire fine, but the old
    # exit-0 gate never passed, waited the full window, and bailed WITHOUT
    # replaying (dropping every pending oneshot across the reboot). Accept any
    # booted-and-reachable state; keep waiting only while it's still coming up.
    # Log the last observed state so a real failure stays diagnosable.
    state=""
    for _ in $(seq 1 36); do   # 36 * 5s = 180s, for slow SD-card boots
        state="$(systemctl --user is-system-running 2>/dev/null)"
        case "$state" in
            running|degraded|maintenance) break ;;
        esac
        sleep 5
    done
    case "$state" in
        running|degraded|maintenance) : ;;
        *)
            log "ERROR: user systemd manager not ready (last state: '${state:-unreachable}') after 180s; cannot replay."
            exit 1
            ;;
    esac
fi

get_field() { # get_field FILE NAME
    sed -n "s/^$2: //p" "$1" | head -n 1
}

NOW="$(date +%s)"
STAGGER=15
replayed=0 fired=0 skipped=0 bad=0 stale=0

for f in "$SPOOL_DIR"/*.oneshot; do
    [ -e "$f" ] || continue

    unit="$(get_field "$f" UNIT)"
    fire_at="$(get_field "$f" FIRE_AT)"
    label="$(get_field "$f" LABEL)"

    # Restore the scheduling shard's identity (see schedule-oneshot.sh).
    # get_field reads the whole file, so only header lines (before COMMAND:)
    # count; a COMMAND body line starting "HIVE_IDENTITY: " must not match.
    env_args=()
    ident="$(sed -n '/^COMMAND:$/q;s/^HIVE_IDENTITY: //p' "$f" | head -n 1)"
    [ -n "$ident" ] && env_args+=("--setenv=HIVE_IDENTITY=$ident")
    ident="$(sed -n '/^COMMAND:$/q;s/^AMOS_AGENT: //p' "$f" | head -n 1)"
    [ -n "$ident" ] && env_args+=("--setenv=AMOS_AGENT=$ident")

    if [ -z "$unit" ] || ! [[ "$fire_at" =~ ^[0-9]+$ ]]; then
        log "MALFORMED: $f — leaving in place for manual inspection"
        bad=$((bad + 1))
        continue
    fi

    # Already live (replay run without an intervening reboot) — leave it alone.
    if [ "$DRYRUN" != "1" ] && \
       { systemctl --user is-active --quiet "${unit}.timer" 2>/dev/null || \
         systemctl --user is-active --quiet "${unit}.service" 2>/dev/null; }; then
        log "SKIP (already live): $label"
        skipped=$((skipped + 1))
        continue
    fi

    if [ "$fire_at" -le "$NOW" ] && [ $((NOW - fire_at)) -gt "$MAX_MISSED" ]; then
        # Missed by more than the cap: firing now would be a stale surprise.
        log "STALE (missed deadline $(date -d "@$fire_at" -Is), not fired, moved to stale/): $label"
        stale=$((stale + 1))
        if [ "$DRYRUN" != "1" ]; then
            mkdir -p "$SPOOL_DIR/stale" && mv -f "$f" "$SPOOL_DIR/stale/" \
                || log "ERROR: could not move $f to stale/"
        fi
    elif [ "$fire_at" -le "$NOW" ]; then
        # Deadline passed during downtime — fire now, staggered so a backlog
        # doesn't land in the same instant.
        log "FIRE-NOW (missed deadline $(date -d "@$fire_at" -Is)): $label"
        fired=$((fired + 1))
        if [ "$DRYRUN" != "1" ]; then
            systemd-run --user \
                --unit="$unit" \
                --on-active="${STAGGER}s" \
                --timer-property=AccuracySec=1s \
                --timer-property=RemainAfterElapse=no \
                "${env_args[@]}" \
                "$SCRIPT_DIR/oneshot-exec.sh" "$f" \
                || log "ERROR: systemd-run failed for $label ($f left in spool)"
            STAGGER=$((STAGGER + 5))
        fi
    else
        log "RESCHEDULE (fires $(date -d "@$fire_at" -Is)): $label"
        replayed=$((replayed + 1))
        if [ "$DRYRUN" != "1" ]; then
            systemd-run --user \
                --unit="$unit" \
                --on-calendar="$(date -d "@$fire_at" '+%Y-%m-%d %H:%M:%S')" \
                --timer-property=AccuracySec=1s \
                --timer-property=RemainAfterElapse=no \
                "${env_args[@]}" \
                "$SCRIPT_DIR/oneshot-exec.sh" "$f" \
                || log "ERROR: systemd-run failed for $label ($f left in spool)"
        fi
    fi
done

log "Replay done: $replayed rescheduled, $fired fired (missed), $skipped already live, $stale stale, $bad malformed."
