#!/usr/bin/env bash
# cli-upgrade-watchdog.sh — Auto-revert Claude CLI upgrade if agents can't process messages
#
# Runs after a CLI upgrade. Checks every 30s for 5 minutes whether any agent
# has successfully processed a message since the upgrade timestamp.
# If yes → cleanup backup, exit happy.
# If no after 5 min → revert CLI, restart agent server.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"
CLAUDE_PKG="/usr/lib/node_modules/@anthropic-ai/claude-code"
BACKUP_DIR="${CLAUDE_PKG}.v2.1.37-backup"
UPGRADE_MARKER="${KARAKOS_HOME}/data/cli-upgrade-timestamp"
# HESTIA 2026-09-05: message_queue is the Pi's; off it we read the replica
# (bin/mirror-agent-server-db.sh; lib/queue_db.py MIRROR_DB — the separate
# queue-mirror.db replica was retired 2026-09-23). This also fixes a standing
# bug — the path was ${WORKSPACE}/data/agent-server.db, a 0-byte file since
# March, so this watchdog counted rows in an empty database and found none.
DB="${QUEUE_DB:-${AGENT_SERVER_DB_MIRROR:-$HOME/.karakos/data/agent-server-mirror.db}}"
LOG="${KARAKOS_HOME}/logs/cli-upgrade.log"
POKE="${WORKSPACE}/bin/poke-amos.sh"
# discord-notify.sh wraps scripts/discord_post.py, which hits the Discord REST
# API directly (requests) — independent of the agent server, so revert alerts
# still fire when the server is the thing that's broken.
DISCORD_NOTIFY="${WORKSPACE}/bin/discord-notify.sh"

log() { echo "[watchdog $(date '+%H:%M:%S')] $*" | tee -a "$LOG"; }

# Read upgrade timestamp
if [[ ! -f "$UPGRADE_MARKER" ]]; then
    log "No upgrade marker found — nothing to watch"
    exit 0
fi

UPGRADE_TS=$(cat "$UPGRADE_MARKER")
log "Watching for successful message processing since epoch $UPGRADE_TS"

# Send a test poke to Amos after a brief startup delay
sleep 15
log "Sending test poke to verify agent processing..."
bash "$POKE" --agent amos --source watchdog --silent "CLI upgrade health check — respond to confirm" 2>/dev/null || true

check_messages_processed() {
    # Check if any message was processed (state=2) after upgrade timestamp
    # The created_at in DB is ISO format, convert upgrade_ts to comparable format
    local upgrade_iso
    upgrade_iso=$(date -u -d "@$UPGRADE_TS" '+%Y-%m-%d %H:%M:%S' 2>/dev/null || date -u '+%Y-%m-%d %H:%M:%S')

    local count
    count=$(sqlite3 "$DB" "SELECT COUNT(*) FROM message_queue WHERE processed = 2 AND created_at > '$upgrade_iso';" 2>/dev/null || echo "0")
    echo "$count"
}

# Poll for 5 minutes (10 checks, 30s apart)
for i in $(seq 1 10); do
    sleep 30
    processed=$(check_messages_processed)
    log "Check $i/10: $processed messages processed since upgrade"

    if [[ "$processed" -gt 0 ]]; then
        log "SUCCESS — agents are processing messages on new CLI version"
        log "Cleaning up backup..."

        # Need root to remove the backup
        if sudo rm -rf "$BACKUP_DIR" 2>/dev/null; then
            log "Backup removed"
        else
            log "Could not remove backup (needs root) — leaving it. Not critical."
        fi

        rm -f "$UPGRADE_MARKER"

        # Post success to Discord
        bash "$DISCORD_NOTIFY" signals "CLI upgrade verified — agents processing normally on $(claude --version 2>/dev/null || echo 'new version')" 2>/dev/null || true

        log "Watchdog complete — upgrade successful"
        exit 0
    fi
done

# 5 minutes elapsed, no messages processed — REVERT
log "REVERT — no messages processed in 5 minutes after upgrade"

# Post alert to Discord via direct webhook (in case agent server is broken)
bash "$DISCORD_NOTIFY" signals "CLI upgrade REVERTED — agents failed to process messages within 5 minutes. Rolling back." 2>/dev/null || true

# Revert (needs root)
if sudo rm -rf "$CLAUDE_PKG" && sudo mv "$BACKUP_DIR" "$CLAUDE_PKG"; then
    log "CLI reverted to backup"
else
    log "REVERT FAILED — manual intervention needed"
    log "Backup is at: $BACKUP_DIR"
    log "Current (broken) is at: $CLAUDE_PKG"
    exit 1
fi

rm -f "$UPGRADE_MARKER"

# Restart agent server
log "Restarting agent server with reverted CLI..."
# System unit, not --user, so restart it through sudo.
sudo -n systemctl restart claude-agent-server.service 2>&1 | tee -a "$LOG" || log "WARNING: claude-agent-server restart failed"

log "Watchdog complete — REVERTED to previous version"
exit 0
