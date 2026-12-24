#!/bin/bash
# relay-restart-when-idle.sh — SHIM (ANDURIL 4.1.1). Restart herald-relay only once the
# build queue is idle. Logic lives in bin/restart-service.sh --when-idle=queue.
# Usage: relay-restart-when-idle.sh [--timeout SECS] [--interval SECS] [--dry-run]
# Exit: 0 restarted (or would have, under --dry-run); 2 timed out still busy; 1 error.
# Kept for callers (bin/gitops-pull-and-restart.py, docs); do not remove before 2026-10-07.
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export RESTART_SERVICE_LEGACY=relay-restart-when-idle.sh
exec "$D/restart-service.sh" herald-relay.service --when-idle=queue "$@"
