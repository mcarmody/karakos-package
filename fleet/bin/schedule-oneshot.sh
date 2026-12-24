#!/bin/bash
# schedule-oneshot.sh — Schedule a one-time command via systemd transient timer
# REPLACES the old (crontab -l; echo ...) | crontab - pattern which caused crontab wipes
#
# Usage: schedule-oneshot.sh "LABEL" "WHEN" "COMMAND"
#   LABEL  — descriptive name (e.g. "followup-network-scan")
#   WHEN   — systemd calendar spec (e.g. "2026-02-23 09:00:00" or "+15min" or "+2h")
#   COMMAND — the command to run
#
# Examples:
#   schedule-oneshot.sh "check-deploy" "+30min" "$HOME/.karakos/workspace/bin/poke-amos.sh --reply-channel admin 'Check deploy status'"
#   schedule-oneshot.sh "morning-followup" "2026-02-24 09:00:00" "echo hello"
#
# Persistence: transient timers live in /run and die on reboot. Each oneshot is
# spooled to data/oneshot-spool/<unit>.oneshot (with the COMPUTED absolute fire
# time) before scheduling. bin/oneshot-exec.sh runs the command and removes the
# spool entry; bin/oneshot-replay.sh (@reboot via config/crontab.known-good)
# re-schedules survivors and fires missed-deadline entries immediately.
#
# Env (mainly for tests):
#   ONESHOT_SPOOL_DIR — override spool directory
#   ONESHOT_DRYRUN=1  — write the spool entry but skip systemd-run
#
# Identity: a transient unit inherits the user manager's environment, not the
# scheduling shard's. HIVE_IDENTITY and AMOS_AGENT (both read for identity by
# scripts/discord_post.py) are therefore passed with --setenv when set, and
# recorded in the spool entry so bin/oneshot-replay.sh can do the same.

set -euo pipefail

if [ $# -lt 3 ]; then
    echo "Usage: schedule-oneshot.sh LABEL WHEN COMMAND" >&2
    exit 1
fi

LABEL="$1"
WHEN="$2"
COMMAND="$3"

# A poke-amos.sh reminder must name where its reply goes. poke-amos defaults to
# silent, so one scheduled without --reply-channel or --silent never reaches
# anyone (a 2026-10-20 token-reduction oneshot posted nowhere on 2026-10-21).
if [[ "$COMMAND" == *poke-amos.sh* ]] && \
   [[ "$COMMAND" != *--reply-channel* && "$COMMAND" != *--silent* && "$COMMAND" != *--dry-run* ]]; then
    echo "schedule-oneshot: a poke-amos.sh command needs --reply-channel <channel> (where the reply should post) or --silent (no post). poke-amos defaults to silent, so a reminder without either never reaches anyone." >&2
    exit 2
fi

# A hive call's output goes only to #hive or nowhere, and a oneshot scheduled
# now fires later, when the call marker is gone. So refuse, at schedule time, a
# command that would post to another channel (NIENNA N-2026-10-07-041: an agent
# scheduled a #lounge post to get around scripts/discord_post.py's refusal).
# Marker name and liveness mirror discord_post.py's _answering_hive_call(); keep
# them in step.
if [ -n "${HIVE_IDENTITY:-}" ]; then
    _SO_WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    _SO_STATE="${KARAKOS_STATE_DIR:-$_SO_WS/state}"
    _SO_AGENT="$HIVE_IDENTITY"
    _SO_BASE="${AMOS_AGENT:-}"; _SO_BASE="${_SO_BASE%%::*}"
    _SO_KEY="${AMOS_AGENT:-}"; _SO_KEY="${_SO_KEY#*::}"
    if [ "${AMOS_BATCH:-}" = "1" ]; then
        _SO_AGENT="${HIVE_IDENTITY}__${AMOS_AGENT:-batch}"
    elif [[ "${AMOS_AGENT:-}" == *::* ]] && [ -n "$_SO_KEY" ] && [ "$_SO_BASE" = "$HIVE_IDENTITY" ]; then
        _SO_AGENT="${HIVE_IDENTITY}__${_SO_KEY}"
    fi
    _SO_MARKER="$_SO_STATE/${_SO_AGENT}-hive-call-depth"
    _SO_LIVE=0
    if [ -f "$_SO_MARKER" ]; then
        # A marker older than 30 min is a crashed turn's leftover, not a live call.
        _SO_MTIME="$(stat -c %Y "$_SO_MARKER" 2>/dev/null || echo 0)"
        if [ $(( $(date +%s) - _SO_MTIME )) -lt 1800 ]; then _SO_LIVE=1; fi
    fi
    _SO_POST_RE='discord_post\.py|discord-notify|--reply-channel'
    _SO_DIRECT_RE='discord_post\.py|discord-notify'
    _SO_HIVE_RE='--reply-channel[ =]hive([^[:alnum:]_]|$)'
    _SO_ANYCH_RE='--reply-channel[ =]'
    _SO_HIVE_ID="$(python3 "${KARAKOS_CORE:-$_SO_WS}/lib/household.py" channel-id hive 2>/dev/null || true)"
    if [ "$_SO_LIVE" = 1 ]; then
        # Judge each command segment on its own: a chained second command must
        # not borrow the first one's hive target, hive id or --silent.
        while IFS= read -r _SO_SEG; do
            [[ "$_SO_SEG" =~ $_SO_POST_RE ]] || continue
            _SO_OK=0
            if [[ "$_SO_SEG" =~ $_SO_HIVE_RE ]]; then
                _SO_OK=1
            elif [[ "$_SO_SEG" =~ $_SO_ANYCH_RE ]]; then
                _SO_OK=0   # names a non-hive reply channel
            elif [[ "$_SO_SEG" == *"$_SO_HIVE_ID"* ]]; then
                _SO_OK=1
            elif [[ "$_SO_SEG" == *--silent* ]] && ! [[ "$_SO_SEG" =~ $_SO_DIRECT_RE ]]; then
                _SO_OK=1   # --silent means no post only for a poke, never a direct post
            fi
            if [ "$_SO_OK" = 0 ]; then
                echo "schedule-oneshot: refused: you are answering a hive call; council/hive-call output goes only to #hive (${_SO_HIVE_ID}) or nowhere. Do not schedule a later post to another channel." >&2
                exit 2
            fi
        done < <(printf '%s\n' "$COMMAND" | sed -E 's/(&&|\|\||[;&|`()])/\n/g')
    fi
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"
SPOOL_DIR="${ONESHOT_SPOOL_DIR:-$WORKSPACE_DIR/data/oneshot-spool}"
DRYRUN="${ONESHOT_DRYRUN:-0}"

export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"

# Sanitize label for systemd unit name
UNIT_LABEL="oneshot-$(echo "$LABEL" | tr ' /' '-' | tr -cd '[:alnum:]-')"
SPOOL_FILE="$SPOOL_DIR/$UNIT_LABEL.oneshot"

# Compute the absolute fire time (epoch). The spool must NOT store raw relative
# specs — replaying "+30min" after a reboot would mis-anchor the deadline.
NOW="$(date +%s)"
if [[ "$WHEN" == +* ]]; then
    SPAN_US="$(systemd-analyze timespan "${WHEN#+}" | awk '/μs:|usec:/ {print $2; exit}')"
    if [ -z "$SPAN_US" ]; then
        echo "Could not parse relative time spec '$WHEN'" >&2
        exit 1
    fi
    FIRE_AT=$(( NOW + SPAN_US / 1000000 ))
else
    # A spec with an explicit date is a single instant: date(1) is exact (and a
    # past one is accepted; replay fires missed entries). Anything else
    # ("16:40", "Mon 09:00", "daily") is a RECURRING calendar expression; ask
    # systemd for its next elapse so a past time-of-day rolls forward.
    FIRE_AT=""
    if [[ "$WHEN" =~ [0-9]{4}-[0-9]{2}-[0-9]{2} ]]; then
        FIRE_AT="$(date -d "$WHEN" +%s 2>/dev/null)" || FIRE_AT=""
    fi
    if [ -z "$FIRE_AT" ]; then
        # The "(in UTC):" line is printed only when the local zone is not UTC;
        # under TZ=UTC the "Next elapse:" line already is UTC. Strip the label
        # with sub(), never -F': *', which splits inside HH:MM:SS and drops
        # the minutes ("16:40" fired at 16:00).
        ELAPSE_UTC="$(systemd-analyze calendar "$WHEN" 2>/dev/null | awk '
            /\(in UTC\):/ { sub(/^[^:]*: */, ""); u = $0 }
            /Next elapse:/ && / UTC$/ { sub(/^[^:]*: */, ""); n = $0 }
            END { print (u != "" ? u : n) }')"
        if [ -n "$ELAPSE_UTC" ]; then
            FIRE_AT="$(date -u -d "$ELAPSE_UTC" +%s 2>/dev/null)" || FIRE_AT=""
        fi
    fi
    if [ -z "$FIRE_AT" ]; then
        FIRE_AT="$(date -d "$WHEN" +%s 2>/dev/null)" || {
            echo "Could not parse time spec '$WHEN'" >&2
            exit 1
        }
    fi
fi

# Refuse to clobber the spool entry of a still-pending oneshot with the same label
if [ -e "$SPOOL_FILE" ] && [ "$DRYRUN" != "1" ] && \
   systemctl --user is-active --quiet "${UNIT_LABEL}.timer" 2>/dev/null; then
    echo "A oneshot labeled '$LABEL' is already pending ($SPOOL_FILE)" >&2
    exit 1
fi

# Spool the entry before scheduling so the timer's payload file exists at fire time
mkdir -p "$SPOOL_DIR"
{
    echo "LABEL: $LABEL"
    echo "WHEN: $WHEN"
    echo "FIRE_AT: $FIRE_AT"
    echo "CREATED_AT: $(date -Is)"
    echo "UNIT: $UNIT_LABEL"
    [ -n "${HIVE_IDENTITY:-}" ] && echo "HIVE_IDENTITY: $HIVE_IDENTITY"
    [ -n "${AMOS_AGENT:-}" ] && echo "AMOS_AGENT: $AMOS_AGENT"
    echo "COMMAND:"
    printf '%s\n' "$COMMAND"
} > "$SPOOL_FILE"

if [ "$DRYRUN" = "1" ]; then
    echo "DRYRUN: spooled oneshot '$LABEL' (fire_at=$FIRE_AT) at $SPOOL_FILE"
    exit 0
fi

# Clear any corpse squatting on this unit name. A transient service that exits
# nonzero stays LOADED in the failed state after its timer is gone, and
# systemd-run then refuses the name forever: "Unit <x>.service was already
# loaded or has a fragment file." That once killed a retry chain: one attempt
# failed, so every later attempt N->N+1 hop
# silently could not re-arm, and the finished output sat uncollected. Any labelled
# retry chain is one failed attempt away from the same permanent wedge.
systemctl --user reset-failed "$UNIT_LABEL.service" "$UNIT_LABEL.timer" 2>/dev/null || true

# The timer runs oneshot-exec.sh, which cds to the workspace (so relative paths
# in COMMAND resolve), runs the command, and removes the spool entry.
ENV_ARGS=()
[ -n "${HIVE_IDENTITY:-}" ] && ENV_ARGS+=("--setenv=HIVE_IDENTITY=$HIVE_IDENTITY")
[ -n "${AMOS_AGENT:-}" ] && ENV_ARGS+=("--setenv=AMOS_AGENT=$AMOS_AGENT")
schedule_failed=0
if [[ "$WHEN" == +* ]]; then
    # Relative time like "+30min" or "+2h"
    systemd-run --user \
        --unit="$UNIT_LABEL" \
        --on-active="${WHEN#+}" \
        --timer-property=AccuracySec=1s \
        --timer-property=RemainAfterElapse=no \
        "${ENV_ARGS[@]}" \
        "$SCRIPT_DIR/oneshot-exec.sh" "$SPOOL_FILE" || schedule_failed=1
else
    # Absolute time. Pin the timer to the single computed instant, NOT the raw
    # WHEN: a time-only spec like "16:40" or "Mon 09:00" is a recurring
    # calendar event, so the timer would re-fire daily/weekly after
    # oneshot-exec.sh deleted the spool file (failing every time after).
    systemd-run --user \
        --unit="$UNIT_LABEL" \
        --on-calendar="$(date -d "@$FIRE_AT" '+%Y-%m-%d %H:%M:%S')" \
        --timer-property=AccuracySec=1s \
        --timer-property=RemainAfterElapse=no \
        "${ENV_ARGS[@]}" \
        "$SCRIPT_DIR/oneshot-exec.sh" "$SPOOL_FILE" || schedule_failed=1
fi

if [ "$schedule_failed" = "1" ]; then
    rm -f "$SPOOL_FILE"
    echo "systemd-run failed; spool entry removed" >&2
    exit 1
fi

echo "Scheduled oneshot '$LABEL' for $WHEN"
