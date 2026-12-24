#!/usr/bin/env bash
# delayed-restart.sh — SHIM (ANDURIL 4.1.1). Restart a systemd service after a delay, in
# the background. Logic lives in bin/restart-service.sh --delay.
# Usage: delayed-restart.sh <service> [delay_seconds] [reason] [--dry-run]
# Kept for callers (lib/herald/discord_adapter.py, skills); do not remove before 2026-10-07.
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
args=(); dry=()
for a in "$@"; do
  if [ "$a" = "--dry-run" ]; then dry=(--dry-run); else args+=("$a"); fi
done
if [ ${#args[@]} -lt 1 ]; then
  echo "delayed-restart.sh: Usage: delayed-restart.sh <service> [delay_seconds] [reason]" >&2
  exit 1
fi
export RESTART_SERVICE_LEGACY=delayed-restart.sh
exec "$D/restart-service.sh" "${args[0]}" --delay "${args[1]:-5}" \
  --reason "${args[2]:-no reason given}" "${dry[@]}"
