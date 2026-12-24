#!/usr/bin/env bash
# voicemode.sh — Toggle or set TTS voicemode, per-agent.
#
# Usage:
#   voicemode.sh [agent]          # toggle (default agent: amos)
#   voicemode.sh [agent] on       # enable
#   voicemode.sh [agent] off      # disable
#   voicemode.sh [agent] status   # show current state
#
# State files: /tmp/karakos/voicemode-<agent>
# Legacy /tmp/karakos/voicemode is kept as a global fallback.

VOICEMODE_DIR="/tmp/karakos"
mkdir -p "$VOICEMODE_DIR"

# Parse: first arg is agent if it's not a known action
AGENT="amos"
ACTION="toggle"

if [[ $# -ge 1 ]]; then
    case "$1" in
        on|off|toggle|status) ACTION="$1" ;;
        *)
            AGENT="$1"
            if [[ $# -ge 2 ]]; then
                ACTION="$2"
            fi
            ;;
    esac
fi

VOICEMODE_FILE="$VOICEMODE_DIR/voicemode-$AGENT"

current="off"
if [[ -f "$VOICEMODE_FILE" ]]; then
    current=$(cat "$VOICEMODE_FILE" 2>/dev/null || echo "off")
fi

case "$ACTION" in
    on)     echo "on"  > "$VOICEMODE_FILE"; echo "Voicemode ($AGENT): on" ;;
    off)    echo "off" > "$VOICEMODE_FILE"; echo "Voicemode ($AGENT): off" ;;
    toggle)
        if [[ "$current" == "on" ]]; then
            echo "off" > "$VOICEMODE_FILE"; echo "Voicemode ($AGENT): off"
        else
            echo "on" > "$VOICEMODE_FILE"; echo "Voicemode ($AGENT): on"
        fi
        ;;
    status) echo "Voicemode ($AGENT): $current" ;;
    *)      echo "Usage: voicemode.sh [agent] [on|off|toggle|status]"; exit 1 ;;
esac
