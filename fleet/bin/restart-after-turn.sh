#!/bin/bash
# restart-after-turn.sh — SHIM (ANDURIL 4.1.1). Restart a service WITHOUT killing the turn
# doing it: defers past the end of the current turn (default 45s). Logic lives in
# bin/restart-service.sh --after-turn.
# Usage: restart-after-turn.sh SERVICE [SERVICE...] [--delay SECONDS] [--dry-run]
# Kept for callers (skills, schedule-oneshot docs); do not remove before 2026-10-07.
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export RESTART_SERVICE_LEGACY=restart-after-turn.sh
exec "$D/restart-service.sh" --after-turn "$@"
