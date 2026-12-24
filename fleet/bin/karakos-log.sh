#!/usr/bin/env bash
# karakos-log.sh — the one logger behind log-action.sh, log-heartbeat.sh,
# log-interaction.sh and heartbeat-log.sh (ANDURIL consolidation, 2026-09-30).
#
# The four old scripts write three DIFFERENT files in three different formats,
# so this does not unify the formats — it unifies the entry point. Each
# subcommand writes exactly what its old script wrote. The old script names
# stay as one-line shims (HEARTBEAT.md and the drift rules in
# bin/lib/drift_rules.py R22 match on them by name).
#
# Usage:
#   karakos-log.sh action <ACTION_TYPE> [key=value ...]
#       append "<ts> <TYPE> <details>" to ~/.karakos/agents/main/audit.log
#   karakos-log.sh heartbeat "<checked,csv>" "<actions,csv>"
#       append a JSON line to observations/heartbeat-log.jsonl
#   karakos-log.sh interaction [<type> "<user message>" "<my response>"]
#       append a JSON line to observations/interactions.jsonl
#   karakos-log.sh heartbeat-end [--stdin | --file PATH | "short tag"]
#       end-of-heartbeat wrapper: taskboard counts, queue-misfile guard,
#       then heartbeat + interaction + action(HEARTBEAT_END) in one call

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"

log_action() {
    local AUDIT_LOG="${HOME}/.karakos/agents/main/audit.log"
    local ACTION_TYPE="${1:-UNKNOWN}"
    shift || true
    local TIMESTAMP DETAILS
    TIMESTAMP=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    DETAILS="$*"
    # Ensure the audit directory exists — under `set -e` a missing dir would
    # otherwise abort the caller (e.g. the heartbeat's HEARTBEAT_START log).
    mkdir -p "$(dirname "${AUDIT_LOG}")"
    echo "${TIMESTAMP} ${ACTION_TYPE} ${DETAILS}" >> "${AUDIT_LOG}"
}

log_heartbeat() {
    local LOG_FILE="$WORKSPACE/observations/heartbeat-log.jsonl"
    local CHECKED="${1:-}"        # Comma-separated list of what was checked
    local ACTIONS="${2:-}"        # Comma-separated list of actions taken

    mkdir -p "$(dirname "$LOG_FILE")"
    touch "$LOG_FILE"

    # Build the entry with jq so a quote or backslash in a note is escaped, not
    # pasted raw (2026-09-26: a backslash in a note left an invalid line 97).
    # Split on commas exactly as before; the entry is validated before it is
    # appended, so a bad call can no longer poison the whole file.
    local ENTRY
    ENTRY=$(jq -nc \
      --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
      --arg checked "$CHECKED" \
      --arg actions "$ACTIONS" \
      --arg dow "$(TZ=America/Los_Angeles date +%A)" \
      --arg tod "$(TZ=America/Los_Angeles date +%H:%M)" \
      '{timestamp: $ts, type: "heartbeat", checked: ($checked | split(",")),
        actions: ($actions | split(",")), dayOfWeek: $dow, timeOfDay: $tod}')

    echo "$ENTRY" >> "$LOG_FILE"

    echo "✓ Logged heartbeat: $CHECKED"
}

log_interaction() {
    # The old log-interaction.sh ran WITHOUT `set -e`: a failed append never
    # stopped the final echo or changed the exit code. Keep that.
    set +e +u +o pipefail
    local LOG_FILE="$KARAKOS_HOME/observations/interactions.jsonl"
    local TIMESTAMP
    TIMESTAMP=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

    if [ $# -eq 0 ]; then
        # General session end log
        echo "{\"timestamp\":\"$TIMESTAMP\",\"session\":\"main\",\"interaction_type\":\"session_end\",\"note\":\"Session completed\"}" >> "$LOG_FILE"
        return 0
    fi

    local INTERACTION_TYPE="$1"
    local USER_MESSAGE="${2:-""}"
    local MY_RESPONSE="${3:-""}"

    # jq escapes quotes/backslashes in the free-text fields; hand-built JSON did not.
    jq -nc --arg ts "$TIMESTAMP" --arg type "$INTERACTION_TYPE" \
      --arg user "$USER_MESSAGE" --arg resp "$MY_RESPONSE" \
      '{timestamp: $ts, session: "main", interaction_type: $type, user_message: $user, my_response: $resp}' >> "$LOG_FILE"

    echo "Logged interaction: $INTERACTION_TYPE"
}

heartbeat_end() {
    # The note is prose, and prose never goes in argv (CLAUDE.md): NIENNA
    # flagged amos-shared about eight times from 2026-12-06 for
    # `heartbeat-log.sh "note"`, the form HEARTBEAT.md itself taught. --stdin
    # and --file PATH take it without the shell; stdin is read only when asked
    # for, so a bare call never blocks. Newlines flatten to spaces because the
    # note lands in a one-line comma-joined actions string.
    local NOTE=""
    case "${1:-}" in
        --stdin) NOTE="$(cat)" ;;
        --file)
            [ -r "${2:-}" ] || { echo "heartbeat-end: --file not readable: ${2:-}" >&2; exit 1; }
            NOTE="$(cat "$2")" ;;
        *) NOTE="${1:-}" ;;
    esac
    NOTE="$(printf '%s' "$NOTE" | tr '\r\n' '  ' | sed 's/^ *//; s/ *$//')"

    # Pull counts via the taskboard library — one python invocation emits the
    # four counts as space-separated integers, read straight into shell vars.
    local READY IN_PROGRESS BLOCKED DONE_TOTAL
    read -r READY IN_PROGRESS BLOCKED DONE_TOTAL <<EOF
$(python3 - <<'PY'
import sys
import os
sys.path.insert(0, os.environ["KARAKOS_CORE"] + "/lib")
import taskboard  # type: ignore

def count(status: str) -> int:
    try:
        return len(taskboard.list_tasks(assigned="amos", status=status))
    except Exception:
        return -1

print(count("ready"), count("in-progress"), count("blocked"), count("done"))
PY
)
EOF

    local ACTIONS="ready=${READY},in_progress=${IN_PROGRESS},blocked=${BLOCKED},done_total=${DONE_TOTAL}"
    if [ -n "$NOTE" ]; then
        ACTIONS="${ACTIONS},note=${NOTE}"
    fi

    # Queue-misfile guard (2026-08-05). Work queued into a heading the overnight
    # extractor does not read is invisible until the night is already wasted — it
    # has happened four times. Check at the end of every heartbeat, when the
    # session that just wrote tonight.md is still the one being logged.
    # NEVER let this abort the log: `set -e` is on and rc=1 is the ALARM case.
    local TONIGHT_CHECK="skipped" TONIGHT_OUT
    if [ -x "$WORKSPACE/bin/check-tonight-queue.sh" ]; then
        if TONIGHT_OUT=$("$WORKSPACE/bin/check-tonight-queue.sh" --poke 2>&1); then
            TONIGHT_CHECK="ok"
        else
            TONIGHT_CHECK="MISFILE"
            echo "$TONIGHT_OUT" >&2
        fi
    fi
    ACTIONS="${ACTIONS},tonight_queue=${TONIGHT_CHECK}"

    log_heartbeat "taskboard" "$ACTIONS"
    log_interaction heartbeat "" "$ACTIONS"
    set -euo pipefail   # log_interaction relaxed the shell; restore for the rest
    log_action HEARTBEAT_END "ready=${READY}" "in_progress=${IN_PROGRESS}" "blocked=${BLOCKED}"
}

cmd="${1:-}"
[ $# -gt 0 ] && shift
case "$cmd" in
    action)        log_action "$@" ;;
    heartbeat)     log_heartbeat "$@" ;;
    interaction)   log_interaction "$@" ;;
    heartbeat-end) heartbeat_end "$@"; exit 0 ;;
    *)
        echo "usage: karakos-log.sh {action|heartbeat|interaction|heartbeat-end} [args...]" >&2
        exit 2
        ;;
esac
