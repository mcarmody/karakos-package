#!/usr/bin/env bash
# Print the guest half of `status --json`.
# Output: {"state": "absent|stopped|starting|running", "setup_done": bool, "dashboard_url": str, "version": str}
set -euo pipefail

KARAKOS_USER="${KARAKOS_USER:-karakos}"
APP_DIR="${KARAKOS_HOME:-/home/${KARAKOS_USER}/karakos}"

SETUP_DONE="false"
DASHBOARD_URL=""
VERSION=""
STATE="absent"

if [ -d "$APP_DIR" ]; then
    STATE="stopped"
fi

ENV_FILE="${APP_DIR}/config/.env"
if [ -f "$ENV_FILE" ]; then
    SETUP_DONE="true"
    PORT="$(grep -E '^DASHBOARD_PORT=' "$ENV_FILE" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d ' "\r'\''' || true)"
    case "$PORT" in
        ''|*[!0-9]*) PORT="3000" ;;
    esac
    DASHBOARD_URL="http://127.0.0.1:${PORT}"
fi

if [ -d "${APP_DIR}/.git" ] && command -v git >/dev/null 2>&1; then
    VERSION="$(git -C "$APP_DIR" describe --tags --always 2>/dev/null || true)"
fi
if [ -z "$VERSION" ] && [ -f "${APP_DIR}/VERSION" ]; then
    VERSION="$(tr -d ' \r\n' < "${APP_DIR}/VERSION" 2>/dev/null || true)"
fi

if [ -d "$APP_DIR" ] && command -v systemctl >/dev/null 2>&1; then
    SVC_STATE=""
    if [ "$(id -u)" -eq 0 ] && id -u "$KARAKOS_USER" >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
        USER_UID="$(id -u "$KARAKOS_USER")"
        SVC_STATE="$(runuser -u "$KARAKOS_USER" -- env \
            XDG_RUNTIME_DIR="/run/user/${USER_UID}" \
            DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${USER_UID}/bus" \
            systemctl --user is-active karakos-agent-server.service 2>/dev/null || true)"
    else
        SVC_STATE="$(systemctl --user is-active karakos-agent-server.service 2>/dev/null || true)"
    fi
    case "$SVC_STATE" in
        active) STATE="running" ;;
        activating|reloading) STATE="starting" ;;
        *) STATE="stopped" ;;
    esac
fi

json_escape() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\t'/\\t}"
    s="${s//$'\r'/\\r}"
    s="${s//$'\n'/ }"
    printf '%s' "$s"
}

printf '{"state":"%s","setup_done":%s,"dashboard_url":"%s","version":"%s"}\n' \
    "$(json_escape "$STATE")" \
    "$SETUP_DONE" \
    "$(json_escape "$DASHBOARD_URL")" \
    "$(json_escape "$VERSION")"
