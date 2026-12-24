#!/bin/bash
# render-page.sh <url> [waitMs] — rendered HTML of a page, on stdout.
#
# Host-aware, same shape as bin/mcp-exec.sh: on the desktop it runs the
# renderer directly; on the Pi it hops to the desktop and runs it there.
#
# It is never run on the Pi, and that is not only about CPU: the sites this is
# for can return a block page to the Pi and serve the real page to the desktop.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/hosts.sh"

URL=${1:?usage: render-page.sh <url> [waitMs]}
WAIT=${2:-3000}
PI_HOSTNAME="$(karakos_host_name pi)"
DESKTOP_HOST=${KARAKOS_DESKTOP_HOST:-desktop-wsl}
SCRIPT=.karakos/workspace/bin/desktop/render-page.mjs

# RENDER_MODE=status prints {"status","url","redirected"} instead of the HTML.
MODE=${RENDER_MODE:-html}

if [ "$(uname -n)" != "$PI_HOSTNAME" ]; then
  exec env RENDER_MODE="$MODE" node "$HOME/$SCRIPT" "$URL" "$WAIT"
fi

exec ssh -o BatchMode=yes -o ConnectTimeout=10 "$DESKTOP_HOST" \
  env RENDER_MODE="$MODE" node "\$HOME/$SCRIPT" "$(printf '%q' "$URL")" "$WAIT"
