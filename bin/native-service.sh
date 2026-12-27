#!/usr/bin/env bash
# native-service.sh -- manage native Karakos services on Linux (systemd --user)
# and macOS (launchd).
#
# Usage:
#   bin/native-service.sh install|start|stop|restart|status|uninstall
#
# Compatible with /bin/bash 3.2 (macOS default): no associative arrays, mapfile,
# ${x,,}, or empty-array expansion under set -u.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/lib/paths.sh"

VERB="${1:-}"
case "$VERB" in
    install|start|stop|restart|status|uninstall) ;;
    -h|--help|"")
        sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
        [ -n "$VERB" ] && exit 0 || exit 2
        ;;
    *)
        echo "native-service: unknown verb $VERB (expected install|start|stop|restart|status|uninstall)" >&2
        exit 2
        ;;
esac

die() { echo "native-service: $*" >&2; exit 1; }

OS="$(uname -s)"
PY_VENV="$WORKSPACE_ROOT/.venv/bin/python"
if [ -x "$PY_VENV" ]; then
    PY_RUN="$PY_VENV"
else
    PY_RUN="${KARAKOS_PYTHON:-python3}"
fi

RESOLVED_HOME="$("$PY_RUN" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$WORKSPACE_ROOT")"

# --- Linux (systemd --user) ------------------------------------------------
linux_service() {
    UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    case "$VERB" in
        install)
            "$PY_RUN" "$WORKSPACE_ROOT/lib/native_units.py" \
                --home "$WORKSPACE_ROOT" --python "$PY_VENV" --out "$UNIT_DIR" >/dev/null
            systemctl --user daemon-reload
            systemctl --user enable karakos.target >/dev/null
            if command -v loginctl >/dev/null 2>&1; then
                loginctl enable-linger "$USER" 2>/dev/null \
                    || echo "WARNING: could not enable linger; units stop at logout" >&2
            fi
            ;;
        start)
            systemctl --user start karakos.target
            ;;
        stop)
            systemctl --user stop karakos.target
            ;;
        restart)
            systemctl --user daemon-reload
            systemctl --user restart karakos.target
            ;;
        status)
            systemctl --user status karakos.target 'karakos-*'
            ;;
        uninstall)
            systemctl --user stop karakos.target 2>/dev/null || true
            systemctl --user disable karakos.target >/dev/null 2>&1 || true
            for f in "$UNIT_DIR"/karakos-*.service "$UNIT_DIR"/karakos.target; do
                [ -e "$f" ] || continue
                rm -f "$f"
            done
            systemctl --user daemon-reload 2>/dev/null || true
            echo "Uninstalled systemd units. Kept:"
            echo "  Data:     $WORKSPACE_ROOT/data"
            echo "  Config:   $WORKSPACE_ROOT/config"
            echo "  Checkout: $WORKSPACE_ROOT"
            ;;
    esac
}

# --- macOS (launchd) -------------------------------------------------------
PLIST_DIR="${KARAKOS_LAUNCHD_DIR:-$HOME/Library/LaunchAgents}"
LABEL_PREFIX="org.karakos."

launchd_domain() {
    local uid
    uid="$(id -u)"
    if launchctl print "gui/$uid" >/dev/null 2>&1; then
        printf '%s\n' "gui/$uid"
    else
        printf '%s\n' "user/$uid"
    fi
}

plist_home() {
    "$PY_RUN" - "$1" <<'PYEOF'
import os, plistlib, sys
path = sys.argv[1]
try:
    with open(path, "rb") as f:
        data = plistlib.load(f)
except Exception:
    sys.exit(0)
args = data.get("ProgramArguments") or []
for i, tok in enumerate(args):
    if tok == "--home" and i + 1 < len(args):
        print(os.path.realpath(args[i + 1]))
        break
PYEOF
}

list_programs() {
    "$PY_RUN" - "$WORKSPACE_ROOT/lib" <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
from native_units import PROGRAMS
for name, spec in PROGRAMS.items():
    print(f"{name} {int(spec[2])}")
PYEOF
}

check_plist_ownership() {
    local plist existing
    for plist in "$PLIST_DIR/${LABEL_PREFIX}"*.plist; do
        [ -e "$plist" ] || continue
        existing="$(plist_home "$plist")"
        if [ -n "$existing" ] && [ "$existing" != "$RESOLVED_HOME" ]; then
            die "$(basename "$plist") belongs to another checkout ($existing); refusing to overwrite"
        fi
    done
}

wait_unloaded() {
    local domain="$1" label="$2" limit="$3" elapsed=0
    while [ "$elapsed" -lt "$limit" ]; do
        if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
        elapsed=$((elapsed + 1))
    done
    return 1
}

mac_stop_one() {
    local domain="$1" label="$2" timeout="$3" wait_limit
    wait_limit=$((timeout + 5))
    if launchctl print "$domain/$label" >/dev/null 2>&1; then
        launchctl bootout "$domain/$label" >/dev/null 2>&1 || true
        wait_unloaded "$domain" "$label" "$wait_limit" \
            || echo "WARNING: $label did not unload within ${wait_limit}s" >&2
    fi
}

mac_service() {
    local domain prog timeout label plist existing out state pid all_ok
    domain="$(launchd_domain)"

    case "$VERB" in
        install)
            mkdir -p "$PLIST_DIR" "$WORKSPACE_ROOT/logs/native"
            check_plist_ownership
            "$PY_RUN" "$WORKSPACE_ROOT/lib/native_launchd.py" \
                --home "$WORKSPACE_ROOT" --python "$PY_VENV" --out "$PLIST_DIR" >/dev/null
            ;;
        start)
            mkdir -p "$WORKSPACE_ROOT/logs/native"
            while read -r prog timeout; do
                [ -n "$prog" ] || continue
                label="${LABEL_PREFIX}${prog}"
                plist="$PLIST_DIR/${label}.plist"
                [ -f "$plist" ] || die "$plist not found; run bin/native-service.sh install first"
                if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
                    launchctl bootstrap "$domain" "$plist"
                fi
            done <<EOF
$(list_programs)
EOF
            ;;
        stop)
            while read -r prog timeout; do
                [ -n "$prog" ] || continue
                label="${LABEL_PREFIX}${prog}"
                mac_stop_one "$domain" "$label" "$timeout"
            done <<EOF
$(list_programs)
EOF
            ;;
        restart)
            "$0" stop
            "$0" start
            ;;
        status)
            all_ok=0
            while read -r prog timeout; do
                [ -n "$prog" ] || continue
                label="${LABEL_PREFIX}${prog}"
                if out="$(launchctl print "$domain/$label" 2>/dev/null)"; then
                    state="$(printf '%s\n' "$out" | sed -n 's/^[[:space:]]*state = \([^[:space:]]*\).*/\1/p' | head -n 1)"
                    pid="$(printf '%s\n' "$out" | sed -n 's/^[[:space:]]*pid = \([0-9][0-9]*\).*/\1/p' | head -n 1)"
                    [ -n "$state" ] || state="unknown"
                    [ -n "$pid" ] || pid="-"
                    echo "$label: $state (pid $pid)"
                    if [ "$state" != "running" ]; then
                        all_ok=1
                    fi
                else
                    echo "$label: not loaded (pid -)"
                    all_ok=1
                fi
            done <<EOF
$(list_programs)
EOF
            exit "$all_ok"
            ;;
        uninstall)
            for plist in "$PLIST_DIR/${LABEL_PREFIX}"*.plist; do
                [ -e "$plist" ] || continue
                existing="$(plist_home "$plist")"
                if [ -z "$existing" ] || [ "$existing" != "$RESOLVED_HOME" ]; then
                    echo "Leaving $(basename "$plist") alone (belongs to ${existing:-unknown})"
                    continue
                fi
                label="$(basename "$plist" .plist)"
                mac_stop_one "$domain" "$label" 10
                rm -f "$plist"
            done
            echo "Uninstalled launchd services. Kept:"
            echo "  Data:     $WORKSPACE_ROOT/data"
            echo "  Config:   $WORKSPACE_ROOT/config"
            echo "  Checkout: $WORKSPACE_ROOT"
            ;;
    esac
}

case "$OS" in
    Linux*)  linux_service ;;
    Darwin*) mac_service ;;
    *)       die "unsupported OS: $OS" ;;
esac
