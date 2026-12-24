#!/bin/bash
# relay-reload.sh <relay-name> — send SIGHUP to a relay so it re-reads its
# config (bin/lib/relay_config.py) without a restart.
#
# Resolves the unit and its scope (system vs. user) and uses `systemctl kill`,
# which is a no-op when the unit is inactive. Never `kill -HUP $(systemctl show
# -p MainPID …)`: MainPID prints 0 for a stopped unit and `kill -HUP 0` signals
# the caller's whole process group.
set -euo pipefail

name="${1:-}"
[[ -n "$name" ]] || { echo "usage: relay-reload.sh <relay-name|unit>" >&2; exit 2; }
unit="${name%.service}.service"

if [[ -e "/etc/systemd/system/$unit" ]]; then
    scope=system
    # Signalling a system unit needs root (polkit otherwise answers
    # "Interactive authentication required"), hence sudo -n.
    sysctl=(systemctl); (( EUID == 0 )) || sysctl=(sudo -n systemctl)
elif [[ -e "$HOME/.config/systemd/user/$unit" ]]; then
    scope=user
    export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
    sysctl=(systemctl --user)
else
    echo "relay-reload: no unit '$unit' in /etc/systemd/system or ~/.config/systemd/user" >&2
    exit 1
fi

if ! "${sysctl[@]}" is-active --quiet "$unit"; then
    echo "relay-reload: $unit ($scope) is not active — nothing to signal" >&2
    exit 1
fi

# --kill-whom=main, NOT the default "all": agent-chat-relay spawns children
# inside the unit cgroup (poke-amos.sh, a `claude` gate subprocess) whose
# default SIGHUP disposition is terminate. A whole-cgroup kill during
# poke() drops the in-flight wake with one log line ("poke failed:") and no
# retry — advance_cursor() already ran, so the cron backstop (which only
# covers the whole process being dead) never re-delivers it. Found
# 2026-09-04.
"${sysctl[@]}" kill --kill-whom=main -s HUP "$unit"
echo "relay-reload: sent SIGHUP to $unit ($scope)"
[[ $scope == system ]] && jflag="" || jflag="--user "
echo "  confirm: journalctl ${jflag}-u $unit -n 3 --no-pager"
