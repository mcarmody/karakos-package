#!/usr/bin/env bash
# dashboard-ready.sh — readiness predicate for skills/dashboard-deploy.
#
# Friction M-3 (mnemosyne, 2026-08-14): deploy.sh runs ~6min in the
# background per the skill's own guidance, and nothing answered "is it
# done" in one shot — one incident logged nine hand-rolled polls (log
# tail, then systemctl is-active, then BUILD_ID grep) across 32 minutes.
# This composes with bin/wait-for.sh instead of another hand-rolled loop:
#
#   $HOME/.karakos/workspace/bin/wait-for.sh \
#     "$HOME/.karakos/workspace/bin/dashboard-ready.sh" --timeout 600 --long
#
# Exits 0 only when all three hold:
#   1. a real production build exists (.next/BUILD_ID present)
#   2. dashboard.service is active
#   3. the app actually answers (health URL returns 200)
#
# The BUILD_ID check is the one a naive "is-active + 200" pair can't do:
# deploy.sh's own recovery trap restarts the service on a failed build, so
# a dead deploy can leave a green, 200-answering service running the
# PRE-deploy bundle. Checking BUILD_ID's mtime is newer than this script's
# own start would be more precise still, but presence is enough to fail
# fast during the build window, when BUILD_ID is briefly absent entirely.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

APP_DIR="$KARAKOS_HOME/apps/dashboard"
SERVICE="dashboard.service"
PORT="${DASHBOARD_PORT:-3000}"
HEALTH_URL="http://localhost:${PORT}/login"

[[ -f "$APP_DIR/.next/BUILD_ID" ]] || exit 1
sudo -n systemctl is-active "$SERVICE" >/dev/null 2>&1 || exit 1

status=$(curl -s -o /dev/null -w '%{http_code}' "$HEALTH_URL" 2>/dev/null || echo "000")
[[ "$status" == "200" ]] || exit 1

exit 0
