#!/bin/bash
# check_feeds.sh - Poll RSS feeds and update reading state

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FEEDS_FILE="$SCRIPT_DIR/feeds.json"
STATE_FILE="$SCRIPT_DIR/state.json"

# Ensure state file exists
touch "$STATE_FILE"
[ -s "$STATE_FILE" ] || echo '{}' > "$STATE_FILE"

# Python script for feed processing (using exported variables)
python3 "$SCRIPT_DIR/scripts/check_feeds.py"

echo "✓ RSS feeds checked"
exit 0
