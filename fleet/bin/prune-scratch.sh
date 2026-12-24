#!/bin/bash
# prune-scratch.sh — remove workspace-root scratch/ content older than 7 days.
#
# specs/2026-09-19-persist-scratch-interstitials-thinking.md decision #3:
# scratch/ is working state, not a store of record, and nothing ever
# reclaimed its disk. Runs on BOTH hosts (Pi via cc-nightly-hygiene.sh,
# desktop via its own crontab.known-good line) because scratch/ is a
# per-host local dir, not synced — a single-host cron here would leave the
# other host's copy growing forever, the same failure class as the
# morning-report-inserts incident (CLAUDE.md, TARTARUS section).

. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"
SCRATCH="$WORKSPACE/scratch"

[ -d "$SCRATCH" ] || exit 0

find "$SCRATCH" -mindepth 1 -type f -mtime +7 -delete
find "$SCRATCH" -mindepth 1 -type d -empty -delete
