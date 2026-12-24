#!/usr/bin/env bash
# Request a fresh (no --resume) respawn of the live Amos tmux session.
#
# Writes a sentinel the pty-supervisor consumes on its next idle tick, which is
# after the current turn's reply has already been delivered. Does NOT kill
# anything here: killing the tmux session directly is the wrong move, because
# the supervisor's liveness path respawns a dead session WITH --resume, which
# is exactly the flag we're trying to avoid.
set -euo pipefail

REASON="${1:-agent self-initiated (no reason given)}"
# Per-agent sentinel (2026-08-20): target the leg you are running on.
AGENT="${HIVE_IDENTITY:-amos}"
if [[ "${AGENT}" == "amos" ]]; then
  STATE_FILE="${HOME}/.karakos/workspace/state/amos-respawn-request"
else
  STATE_FILE="${HOME}/.karakos/workspace/state/${AGENT}-respawn-request"
fi
SUPERVISOR="amos_supervisor.py"

if ! pgrep -f "${SUPERVISOR}" >/dev/null 2>&1; then
  echo "REFUSED: ${SUPERVISOR} is not running — nothing would consume this request." >&2
  echo "The session would keep running and the sentinel would sit there stale." >&2
  exit 1
fi

if [[ -f "${STATE_FILE}" ]]; then
  echo "NOTE: a respawn request is already pending; overwriting its reason." >&2
fi

mkdir -p "$(dirname "${STATE_FILE}")"
python3 - "$REASON" "$STATE_FILE" <<'PY'
import json, sys, time
reason, path = sys.argv[1], sys.argv[2]
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump({
        "reason": reason,
        "requested_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "requester": "amos-self",
    }, fh)
import os
os.replace(tmp, path)   # atomic: the supervisor polls this path every ~2s
PY

echo "Respawn requested: ${REASON}"
echo "Fires on the supervisor's next idle tick (~2s after this turn's reply lands)."
echo "The new session starts fresh — no --resume, no conversation history."
