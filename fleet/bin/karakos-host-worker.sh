#!/usr/bin/env bash
# karakos-host-worker.sh <agent>__<session_key>: ExecStart of services/units/karakos-host-worker@.service.
# SIRANNON fleet flip (docs/sirannon-fleet-flip.md). The systemd instance name `%i` is the host's own key
# (`<agent>__<session_key>`), so the unit's log and the host's state, socket and
# relay files all carry the same name. Splits it into --agent / --session-key and EXECs the host, so the process the unit
# supervises is karakos_host.py itself (Type=notify, the watchdog, and bin/hive-wake-watcher.py's pgrep on
# `karakos_host.py ... --agent A ... --session-key K` all need that).
#
# --on-demand: the host exits 42 (unit: SuccessExitStatus, no restart, no alert) after the session's idle_timeout_minutes
# (data/shards.json session_workers; 20 for an auto-onboarded channel). Started by hive-wake-watcher.py when a row for the
# session is waiting; the next message starts a new instance, which resumes the stored session id.
# Exit 3 (refused, never restarted) on a malformed instance name.
set -eu
inst="${1:-}"
agent="${inst%%__*}"
key="${inst#*__}"
case "$inst" in
  *__*) ;;
  *) echo "karakos-host-worker.sh: instance '$inst' is not <agent>__<session_key>" >&2; exit 3 ;;
esac
case "$key" in
  ''|*[!0-9]*) echo "karakos-host-worker.sh: session key '$key' is not a Discord channel id" >&2; exit 3 ;;
esac
case "$agent" in
  ''|*[!a-z0-9-]*) echo "karakos-host-worker.sh: agent '$agent' is not a shard name" >&2; exit 3 ;;
esac
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
WS="${AMOS_WORKSPACE:-$(dirname -- "$SCRIPT_DIR")}"
export HIVE_IDENTITY="$agent"
exec "$WS/.venv/bin/python" "$WS/projects/pty-supervisor/karakos_host.py" --agent "$agent" --session-key "$key" --live --on-demand
