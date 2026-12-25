#!/bin/bash
# skill-python.sh <skill-name> — print the correct python interpreter for a
# skill's virtualenv ON THIS HOST.
#
# The problem it solves (found 2026-09-01 during the desktop/Pi parity audit,
# reports/2026-09-01-desktop-pi-agent-parity-audit.md): every per-skill venv
# under skills/*/.venv was built on the Pi and is full of aarch64 binaries.
# The workspace is sshfs-shared with desktop-wsl, which is x86_64, so those
# same paths resolve there and then die:
#
#   $ skills/voice-transcribe/.venv/bin/python -c 'import numpy'
#   bash: .../python: cannot execute binary file: Exec format error
#
# A shared filesystem cannot hold one venv for two architectures, so the venv
# has to be per-host while the invocation stays identical. Desktop venvs live
# on desktop-local disk (NOT in the shared workspace) deliberately: a venv on
# the sshfs mount would read every .so over the network at import time.
#
# Usage, from any script or agent on either host:
#   "$(bin/skill-python.sh voice-transcribe)" scripts/transcribe.py ...
#
# Exits non-zero with a diagnostic if this host has no venv for that skill,
# rather than silently falling back to a system python that lacks the deps.
set -uo pipefail

SKILL=${1:?usage: skill-python.sh <skill-name>}
# Follow links to this script (a git hook, ~/.local/bin) one at a time, stopping before one that
# leads into the engine (a tree holding EXPORT.json): the household's neighbours are not there.
self=${BASH_SOURCE[0]}
while [ -L "$self" ]; do
  to=$(readlink "$self")
  case $to in /*) ;; *) to=$(dirname "$self")/$to ;; esac
  at=$(CDPATH= cd -P "$(dirname "$to")" && pwd) || break
  while [ "$at" != / ] && [ ! -e "$at/EXPORT.json" ]; do at=$(dirname "$at"); done
  [ "$at" = / ] || break
  self=$to
done
WS="$(CDPATH= cd -P "$(dirname "$self")/.." && pwd)"

case "$(uname -m)" in
  aarch64)
    # The Pi: the in-workspace venv is the native one, unchanged.
    CANDIDATE="$WS/skills/$SKILL/.venv/bin/python"
    ;;
  *)
    # Any non-Pi host (desktop-wsl today): host-local, arch-native.
    CANDIDATE="$HOME/.karakos/venvs/skills/$SKILL/bin/python"
    ;;
esac

if [ -x "$CANDIDATE" ]; then
  echo "$CANDIDATE"
  exit 0
fi

echo "skill-python.sh: no venv for skill '$SKILL' on $(uname -m) host $(uname -n)" >&2
echo "skill-python.sh: expected an executable at $CANDIDATE" >&2
echo "skill-python.sh: build it with bin/desktop/build-skill-venvs.sh" >&2
exit 1
