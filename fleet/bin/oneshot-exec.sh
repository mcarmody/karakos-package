#!/bin/bash
# oneshot-exec.sh — Execute a spooled oneshot entry, then remove it from the spool.
#
# Invoked by the transient timers created by bin/schedule-oneshot.sh and
# bin/oneshot-replay.sh. Reads the COMMAND from the spool file (avoids the
# shell-quoting hazards of wrapping COMMAND inline), runs it with the workspace
# as cwd (transient units otherwise run from / and relative paths exit 127),
# and removes the spool entry whether or not the command succeeded — fired is
# fired; replaying side-effectful commands on the next reboot would be worse.
#
# A command that fails is reported, not only logged: the entry moves to
# <spool>/failed/ (replay never reads it) and the leg that armed it gets a
# silent poke. If the poke cannot be sent, a line goes to #signals.
#
# Env (mainly for tests):
#   ONESHOT_ALERT_DIR — directory of poke-amos.sh and discord-notify.sh
#
# Usage: oneshot-exec.sh /path/to/spool-entry.oneshot

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"
ALERT_DIR="${ONESHOT_ALERT_DIR:-$SCRIPT_DIR}"

# report_failure NAME WHAT — tell the leg that armed it. The poke is mirrored to a
# channel, so it names the kept files and never quotes the command or its output.
report_failure() {
    local agent=amos msg
    case "${HIVE_IDENTITY:-}" in amos|amos-*) agent="$HIVE_IDENTITY" ;; esac
    msg="$(mktemp)" || return 1
    {
        echo "One-time timer '$1' failed at $(date '+%Y-%m-%d %H:%M %Z'): $2. It will not run again by itself."
        [ -f "$FAILED_DIR/$1.oneshot" ] && echo "Its command is in $FAILED_DIR/$1.oneshot and its error output is in $FAILED_DIR/$1.err."
        echo "Find out whether its work is still owed. If it is, do it or arm the timer again."
    } > "$msg"
    if ! "$ALERT_DIR/poke-amos.sh" --agent "$agent" --source oneshot --silent --file "$msg" >&2; then
        echo "One-time timer '$1' failed ($2), and $agent could not be told." > "$msg"
        "$ALERT_DIR/discord-notify.sh" --kind alert --origin script signals --file "$msg" >&2 \
            || echo "oneshot-exec: could not report the failure of $1" >&2
    fi
    rm -f "$msg"
}

if [ $# -lt 1 ]; then
    echo "Usage: oneshot-exec.sh SPOOL_FILE (file must exist)" >&2
    exit 1
fi
FAILED_DIR="$(dirname "$1")/failed"
if [ ! -f "$1" ]; then
    echo "oneshot-exec: no spool entry at $1" >&2
    report_failure "$(basename "$1" .oneshot)" "its spool entry is missing, so the command is unknown"
    exit 1
fi

SPOOL_FILE="$1"
NAME="$(basename "$SPOOL_FILE" .oneshot)"

# Out of the replay's reach first, so a crash while reporting cannot re-run it.
keep_failed() {
    mkdir -p "$FAILED_DIR" && mv -f "$SPOOL_FILE" "$FAILED_DIR/" || rm -f "$SPOOL_FILE"
}

# Everything after the "COMMAND:" marker line is the command, verbatim.
COMMAND="$(sed -n '/^COMMAND:$/,$p' "$SPOOL_FILE" | tail -n +2)"

if [ -z "$COMMAND" ]; then
    echo "No COMMAND in spool entry $SPOOL_FILE" >&2
    keep_failed
    report_failure "$NAME" "its spool entry has no command"
    exit 1
fi

cd "$WORKSPACE_DIR"
echo "oneshot-exec: running: $COMMAND" >&2
ERR_FILE="$(mktemp)" || ERR_FILE=/dev/null
/bin/bash -c "$COMMAND" 2> >(tee "$ERR_FILE" >&2)
rc=$?
if [ "$rc" -ne 0 ]; then
    echo "oneshot-exec: command exited $rc" >&2
    keep_failed
    sleep 0.3   # let tee finish; never wait on it, a background child may hold it
    tail -n 50 "$ERR_FILE" > "$FAILED_DIR/$NAME.err" 2>/dev/null
    report_failure "$NAME" "the command exited $rc"
else
    rm -f "$SPOOL_FILE"
fi
[ "$ERR_FILE" = /dev/null ] || rm -f "$ERR_FILE"
exit "$rc"
