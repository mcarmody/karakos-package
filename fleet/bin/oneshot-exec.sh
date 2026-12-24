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
# Usage: oneshot-exec.sh /path/to/spool-entry.oneshot

set -uo pipefail

if [ $# -lt 1 ] || [ ! -f "${1:-}" ]; then
    echo "Usage: oneshot-exec.sh SPOOL_FILE (file must exist)" >&2
    exit 1
fi

SPOOL_FILE="$1"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"

# Everything after the "COMMAND:" marker line is the command, verbatim.
COMMAND="$(sed -n '/^COMMAND:$/,$p' "$SPOOL_FILE" | tail -n +2)"

if [ -z "$COMMAND" ]; then
    echo "No COMMAND in spool entry $SPOOL_FILE" >&2
    rm -f "$SPOOL_FILE"
    exit 1
fi

cd "$WORKSPACE_DIR"
echo "oneshot-exec: running: $COMMAND" >&2
/bin/bash -c "$COMMAND"
rc=$?
[ "$rc" -ne 0 ] && echo "oneshot-exec: command exited $rc" >&2

rm -f "$SPOOL_FILE"
exit "$rc"
