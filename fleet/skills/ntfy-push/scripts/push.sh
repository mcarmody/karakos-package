#!/usr/bin/env bash
# Send a mobile push via ntfy.sh to the principal's phone. Discord-independent.
# Usage: push.sh [-t TITLE] [-p PRIORITY] [-g TAGS] MESSAGE
#   PRIORITY: min|low|default|high|urgent (default: default)
#   TAGS: comma-separated ntfy tags/emoji shortcodes (default: house)
set -euo pipefail

TOPIC_FILE="$HOME/.karakos/secrets/ntfy-topic"
[ -r "$TOPIC_FILE" ] || { echo "ntfy topic secret missing: $TOPIC_FILE" >&2; exit 1; }
TOPIC=$(cat "$TOPIC_FILE")

TITLE="Karakos"
PRIORITY="default"
TAGS="house"
while getopts "t:p:g:" opt; do
  case "$opt" in
    t) TITLE="$OPTARG" ;;
    p) PRIORITY="$OPTARG" ;;
    g) TAGS="$OPTARG" ;;
    *) exit 2 ;;
  esac
done
shift $((OPTIND - 1))
[ $# -ge 1 ] || { echo "usage: push.sh [-t TITLE] [-p PRIORITY] [-g TAGS] MESSAGE" >&2; exit 2; }

CODE=$(curl -s -o /dev/null -w "%{http_code}" \
  -H "Title: $TITLE" -H "Priority: $PRIORITY" -H "Tags: $TAGS" \
  -d "$*" "https://ntfy.sh/$TOPIC")
[ "$CODE" = "200" ] || { echo "ntfy push failed: HTTP $CODE" >&2; exit 1; }

# Mirror the alert into the ANNATAR app (bin/annatar-push.py --send). Best
# effort: a missing sender or a failed hub post never fails the ntfy push.
APUSH="${WORKSPACE:-$HOME/.karakos/workspace}/bin/annatar-push.py"
[ -f "$APUSH" ] || APUSH="$(dirname "$0")/../../../../bin/annatar-push.py"
if [ -f "$APUSH" ]; then
  if curl -s -m 2 -o /dev/null "http://127.0.0.1:3000/"; then
    python3 "$APUSH" --send "$TITLE" "$*" >/dev/null 2>&1 || true
  else
    # The hub runs only on the Pi. From another host (the desktop), hand the push to the Pi.
    # printf %q keeps the title and message as data on the far side.
    REMOTE_ARGS=$(printf '%q %q' "$TITLE" "$*")
    timeout 20 ssh -o BatchMode=yes -o ConnectTimeout=5 pi \
      "python3 ~/.karakos/workspace/bin/annatar-push.py --send $REMOTE_ARGS" >/dev/null 2>&1 || true
  fi
fi
