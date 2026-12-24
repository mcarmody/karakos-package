#!/bin/bash
# cancel-oneshot.sh — Cancel a scheduled oneshot, for real.
#
# Companion to schedule-oneshot.sh. Cancelling a oneshot takes TWO actions and
# both are easy to miss:
#
#   1. Stop the transient timer — which lives in the USER systemd scope,
#      because schedule-oneshot.sh arms it with `systemd-run --user`.
#   2. Remove the spool entry — otherwise bin/oneshot-replay.sh re-arms it at
#      the next reboot (and fires it immediately if its deadline has passed).
#
# Why this script exists (2026-07-24): a bare `systemctl stop oneshot-X.timer`
# from a non-login shell targets the SYSTEM scope, where the unit does not
# exist. It fails with "Interactive authentication required" — and if stderr is
# suppressed, silently. Worse, the obvious verification (`systemctl list-timers
# | grep X`) also reads the system scope, returns nothing, and reads as proof
# the cancel worked. Two oneshots were "cancelled" that way in one afternoon;
# both stayed armed and one fired and re-ran finished work.
#
# Usage: cancel-oneshot.sh LABEL [LABEL...]
#        cancel-oneshot.sh --list          # show armed oneshots (user scope)
#
# LABEL is the same label passed to schedule-oneshot.sh (sanitized identically).
# Exit 0 if every requested label ended up cancelled (or was already gone).

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"
SPOOL_DIR="${ONESHOT_SPOOL_DIR:-$WORKSPACE_DIR/data/oneshot-spool}"

# The whole point: talk to the USER manager, the same one schedule-oneshot.sh
# armed the timer in.
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"

if ! systemctl --user show-environment >/dev/null 2>&1; then
    echo "ERROR: cannot reach the user systemd manager at $XDG_RUNTIME_DIR." >&2
    echo "       Refusing to report a cancel that did not happen." >&2
    exit 1
fi

if [ $# -lt 1 ]; then
    echo "Usage: cancel-oneshot.sh LABEL [LABEL...]" >&2
    echo "       cancel-oneshot.sh --list" >&2
    exit 1
fi

if [ "$1" = "--list" ]; then
    echo "Armed oneshot timers (user scope):"
    systemctl --user list-timers --all 2>/dev/null | grep 'oneshot-' || echo "  (none)"
    echo
    echo "Spool entries (survive reboot, replayed by oneshot-replay.sh):"
    if compgen -G "$SPOOL_DIR/*.oneshot" >/dev/null; then
        for f in "$SPOOL_DIR"/*.oneshot; do echo "  $(basename "$f" .oneshot)"; done
    else
        echo "  (none)"
    fi
    exit 0
fi

RC=0
for LABEL in "$@"; do
    # Accept a full unit name as well as a bare label. `systemctl list-timers`
    # prints "oneshot-foo.timer", so that string is what you have in hand when you
    # decide to cancel something — and pasting it produced "oneshot-oneshot-foo",
    # which matches nothing and reported the cheerful "not armed (nothing to
    # cancel)". That is this script's own failure mode restated: a cancel that
    # silently no-ops while its output reads like success. Strip the prefix and any
    # unit suffix before sanitizing. (Caught 2026-07-29 cancelling a collector.)
    LABEL="${LABEL%.timer}"
    LABEL="${LABEL%.service}"
    LABEL="${LABEL%.oneshot}"
    LABEL="${LABEL#oneshot-}"

    # Must match schedule-oneshot.sh's sanitization exactly or we cancel nothing.
    UNIT_LABEL="oneshot-$(echo "$LABEL" | tr ' /' '-' | tr -cd '[:alnum:]-')"
    SPOOL_FILE="$SPOOL_DIR/$UNIT_LABEL.oneshot"
    did_something=0

    for unit in "$UNIT_LABEL.timer" "$UNIT_LABEL.service"; do
        if systemctl --user cat "$unit" >/dev/null 2>&1; then
            if systemctl --user stop "$unit" >/dev/null 2>&1; then
                echo "stopped $unit"
                did_something=1
            else
                echo "ERROR: failed to stop $unit" >&2
                RC=1
            fi
        fi
    done
    # Transient units vanish once stopped; reset-failed clears any failed
    # remnant so --list stays honest. Never fatal.
    systemctl --user reset-failed "$UNIT_LABEL.timer" "$UNIT_LABEL.service" >/dev/null 2>&1

    if [ -f "$SPOOL_FILE" ]; then
        rm -f "$SPOOL_FILE" && echo "removed spool entry $UNIT_LABEL.oneshot"
        did_something=1
    fi

    # Verify in the scope that actually matters, rather than trusting the stop.
    if systemctl --user list-timers --all 2>/dev/null | grep -q "$UNIT_LABEL"; then
        echo "ERROR: $UNIT_LABEL STILL ARMED after cancel" >&2
        RC=1
    elif [ "$did_something" = "1" ]; then
        echo "cancelled: $LABEL"
    else
        echo "not armed: $LABEL (nothing to cancel)"
    fi
done

exit $RC
