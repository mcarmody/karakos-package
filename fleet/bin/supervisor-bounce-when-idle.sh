#!/usr/bin/env bash
# supervisor-bounce-when-idle.sh — SHIM (ANDURIL 4.1.1). Bounce one PTY supervisor unit
# in a quiet window. Logic lives in bin/restart-service.sh --when-idle=supervisor.
# Usage: supervisor-bounce-when-idle.sh [unit] [tmux-session] [--dry-run]
#   unit default amos-pty-supervisor; tmux-session default amos-pty
# Kept for callers (bin/gitops-pull-and-restart.py, apply-supervisor-watchdog.sh, docs);
# do not remove before 2026-10-07.
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
args=(); dry=()
for a in "$@"; do
  if [ "$a" = "--dry-run" ]; then dry=(--dry-run); else args+=("$a"); fi
done
export RESTART_SERVICE_LEGACY=supervisor-bounce-when-idle.sh
exec "$D/restart-service.sh" "${args[0]:-amos-pty-supervisor}" --when-idle=supervisor \
  --tmux-session "${args[1]:-amos-pty}" "${dry[@]}"
