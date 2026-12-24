#!/bin/bash
# agent-eval-npx.sh — run the agent-eval suite's promptfoo binary.
#
# Resolves to the arch-native install for this host: the host-local tree
# built by bin/desktop/build-agent-eval-node.sh on a non-Pi host, or the
# in-project node_modules on the Pi. Never `npx promptfoo`, which re-fetches
# the package from the registry when the local install is incomplete —
# exactly the failure that kept this suite from ever running (2026-09-01).
#
# cwd stays the caller's, because promptfoo resolves file:// provider and
# test paths relative to the CONFIG file, not the binary.
set -euo pipefail

WS="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
# Resolved through $WS: this script can be reached via a symlink (npm bin link), where
# dirname of the unresolved ${BASH_SOURCE[0]} is the link directory, not the checkout.
. "$WS/bin/lib/hosts.sh"

# Evals never run on the Pi: a model sweep plus a repo test suite is too heavy
# for it. The in-project node_modules fallback that used to sit below is
# deliberately gone, because a working Pi path is how this ends up back on the Pi.
if [ "$(uname -m)" = "aarch64" ] || [ "${HOSTNAME:-$(uname -n)}" = "$(karakos_host_name pi)" ]; then
  echo "agent-eval-npx.sh: evals do not run on the Pi. Run this on the desktop:" >&2
  echo "  ssh desktop-wsl 'cd ~/.karakos/workspace && bin/agent-eval-npx.sh ...'" >&2
  exit 78
fi

CAND="$HOME/.karakos/node/agent-eval/node_modules/.bin/promptfoo"
if [ -x "$CAND" ]; then exec "$CAND" "$@"; fi
echo "agent-eval-npx.sh: no promptfoo binary found. Run" >&2
echo "  bin/desktop/build-agent-eval-node.sh" >&2
exit 127
