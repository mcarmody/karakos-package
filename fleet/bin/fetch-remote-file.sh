#!/bin/bash
# fetch-remote-file.sh — on-demand file pull for any agent, two sources:
#
#   fetch-remote-file.sh discord <cdn-url> [dest-path]
#   fetch-remote-file.sh pi <remote-path> [dest-path]
#
# Why this exists: bin/mirror-pi-attachments.sh closes the *scheduled* half of
# the Pi-only-download problem (every 5 minutes). This closes the *on-demand*
# half — an agent that hits a missing file right now (a fresh Discord
# attachment the 5-minute mirror hasn't run yet, or any other Pi-local path
# it needs immediately) doesn't have to wait or file another escalation.
#
# discord mode: downloads a Discord CDN attachment URL straight to disk.
# These URLs are pre-signed (the `ex=`/`is=`/`hm=` query params) and need no
# bot token — a plain HTTPS GET works. Saved to the SAME layout
# mirror-pi-attachments.sh and the discord_adapter.py downloader use
# (data/attachments/YYYY-MM-DD/<basename>) by default, so a later scheduled
# mirror sync won't create a second, differently-named copy of the same
# file.
#
# pi mode: rsyncs one path (file or directory) from the Pi to the identical
# absolute path here, same one-way, read-only-source pattern as
# mirror-pi-inbox.sh / mirror-pi-attachments.sh. Use this for anything NOT
# already covered by a scheduled mirror — a log file, a one-off report, a
# path a teammate just told you exists over there.
#
# Both modes are best-effort and exit non-zero with a plain message on
# failure — never partial-writes-then-silently-succeeds.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

usage() {
  cat >&2 <<'EOF'
Usage:
  fetch-remote-file.sh discord <cdn-url> [dest-path]
  fetch-remote-file.sh pi <remote-path> [dest-path]
EOF
  exit 1
}

[ $# -ge 2 ] || usage
MODE=$1
SRC=$2
DEST=${3:-}
WORKSPACE=${AMOS_WORKSPACE:-$KARAKOS_HOME}
PI_HOSTS=${PI_HOSTS:-"pi"}

case "$MODE" in
  discord)
    # Strip the query string, sanitize, default dest under data/attachments/.
    filename=$(basename "${SRC%%\?*}")
    filename=$(printf '%s' "$filename" | tr -c 'A-Za-z0-9._-' '_')
    [ -n "$filename" ] || filename="attachment"
    if [ -z "$DEST" ]; then
      day=$(date -u +%Y-%m-%d)
      DEST="$KARAKOS_HOME/data/attachments/$day/$filename"
    fi
    mkdir -p "$(dirname "$DEST")"
    if curl -fsSL --max-time 30 --output "$DEST" "$SRC"; then
      echo "fetch-remote-file: saved $DEST ($(stat -c%s "$DEST" 2>/dev/null || echo '?') bytes)"
    else
      rm -f "$DEST"
      echo "fetch-remote-file: download failed (URL expired? Discord CDN links are time-limited)" >&2
      exit 1
    fi
    ;;

  pi)
    case "$SRC" in
      /*) ;;
      *) echo "fetch-remote-file: pi mode needs an absolute remote path, got: $SRC" >&2; exit 1 ;;
    esac
    [ -n "$DEST" ] || DEST="$SRC"
    mkdir -p "$(dirname "$DEST")"
    ok=0
    for host in $PI_HOSTS; do
      if rsync -a --chmod=D750,F640 --timeout=30 \
           -e "ssh -o BatchMode=yes -o ConnectTimeout=10" \
           "$host:$SRC" "$DEST"; then
        ok=1; break
      fi
      echo "fetch-remote-file: rsync via $host failed, trying next" >&2
    done
    if [ "$ok" = 1 ]; then
      echo "fetch-remote-file: pulled $SRC -> $DEST"
    else
      echo "fetch-remote-file: no Pi host reachable, or remote path doesn't exist" >&2
      exit 1
    fi
    ;;

  *)
    usage
    ;;
esac
