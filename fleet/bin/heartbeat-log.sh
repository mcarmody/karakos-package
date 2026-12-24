#!/usr/bin/env bash
# Shim (ANDURIL consolidation, 2026-09-30): forwards to karakos-log.sh heartbeat-end.
# Name kept: HEARTBEAT.md and bin/lib/drift_rules.py (R22) call/match it.
exec "$(dirname "$(readlink -f "$0")")/karakos-log.sh" heartbeat-end "$@"
