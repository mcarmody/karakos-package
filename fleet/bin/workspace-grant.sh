#!/bin/bash
# workspace-grant.sh — give a user access to specific workspace paths, correctly.
#
# Usage: workspace-grant.sh [--write|--exec] [--no-audit] <user> <path> [<path>...]
#
#   --write     grant rw- instead of r-- (r-x on directories)
#   --exec      grant r-x on files too (r-x on directories, same as default) —
#                for scripts a user needs to run, not just read. Added
#                2026-08-22 after a second agent needed this exact shape for
#                poke-hive.sh/schedule-oneshot.sh and the tool had no way to
#                produce it, forcing a hand-rolled setfacl (imessage-send.sh's
#                earlier ACL is that same one-off, done before this flag
#                existed — the thing this script exists to prevent).
#   --no-audit  skip the closing perms-audit.sh run (e.g. mid-batch)
#
# Encodes the procedure CLAUDE.md mandates in prose (mnemosyne SKILL-1,
# friction-proposals-2026-08-20.md). On the second agent's first night, three
# files got three different ACL shapes for the same intent, and two broke
# before being patched. This does all four steps the same way every time:
#
#   1. Named-user ACL on each target (r-- files, r-x dirs; rw-/rwx with
#      --write). NAMED-USER, not group: a `setfacl -m u:` grant applies on
#      the next syscall; adding a user to a group is invisible to every
#      already-running process — and every agent here is a long-running
#      process (proven 2026-08-19, git EACCES two hours after the group add).
#   2. Traversal (--x) ACLs on every parent directory up to the workspace
#      root — the forgotten step that produces an EACCES that reads like a
#      missing file.
#   3. A matching DEFAULT ACL when the target is a directory, so files
#      created later inherit the grant instead of needing a third pass.
#   4. bin/perms-audit.sh, its exit code surfaced as this command's own.
#
# Never chmod, never `o+`, never broader than the paths named.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="${KARAKOS_WORKSPACE:-$KARAKOS_HOME}"

MODE_FILE="r--"; MODE_DIR="r-x"; DEFAULT_MODE="r-x"
AUDIT=1
while [[ "${1:-}" == --* ]]; do
  case "$1" in
    --write)    MODE_FILE="rw-"; MODE_DIR="rwx"; DEFAULT_MODE="rwx"; shift ;;
    --exec)     MODE_FILE="r-x"; shift ;;
    --no-audit) AUDIT=0; shift ;;
    *) echo "workspace-grant.sh: unknown flag $1" >&2; exit 2 ;;
  esac
done

if [[ $# -lt 2 ]]; then
  echo "usage: workspace-grant.sh [--write] [--no-audit] <user> <path> [<path>...]" >&2
  exit 2
fi

USER_NAME="$1"; shift
if ! id -u "$USER_NAME" >/dev/null 2>&1; then
  echo "workspace-grant.sh: no such user: $USER_NAME" >&2
  exit 2
fi

for path in "$@"; do
  # Resolve relative paths against the workspace root, not the caller's cwd
  # (CLAUDE.md: the cwd is usually NOT the workspace root).
  [[ "$path" == /* ]] || path="$WORKSPACE/$path"
  path="$(realpath -s "$path")"

  if [[ "$path" != "$WORKSPACE"/* ]]; then
    echo "workspace-grant.sh: refusing non-workspace path: $path" >&2
    exit 2
  fi
  if [[ ! -e "$path" ]]; then
    echo "workspace-grant.sh: no such path: $path" >&2
    exit 2
  fi
  # realpath -s above does not follow symlinks, but setfacl does: a symlink
  # inside the workspace pointing outside it would get the grant applied to
  # its out-of-workspace target. Check the fully resolved path too (found
  # 2026-09-25 reviewing PR #199).
  resolved="$(realpath "$path")"
  ws_resolved="$(realpath "$WORKSPACE")"
  if [[ "$resolved" != "$ws_resolved" && "$resolved" != "$ws_resolved"/* ]]; then
    echo "workspace-grant.sh: refusing $path — it resolves outside the workspace ($resolved)" >&2
    exit 2
  fi

  # 1. Target ACL.
  if [[ -d "$path" ]]; then
    setfacl -m "u:${USER_NAME}:${MODE_DIR}" "$path"
    # 3. Default ACL so future files inherit the grant.
    setfacl -d -m "u:${USER_NAME}:${DEFAULT_MODE}" "$path"
    echo "granted ${MODE_DIR} (+default ${DEFAULT_MODE}) on dir  $path"
  else
    setfacl -m "u:${USER_NAME}:${MODE_FILE}" "$path"
    echo "granted ${MODE_FILE} on file $path"
  fi

  # 2. Traversal up to (and including) the workspace root.
  dir="$(dirname "$path")"
  while [[ "$dir" == "$WORKSPACE" || "$dir" == "$WORKSPACE"/* ]]; do
    # --x only, and never downgrade an existing richer entry: -m merges, and
    # an existing r-x/rwx already implies traversal, so skip if any entry set.
    if ! getfacl -c "$dir" 2>/dev/null | grep -q "^user:${USER_NAME}:"; then
      setfacl -m "u:${USER_NAME}:--x" "$dir"
      echo "granted --x traversal on      $dir"
    fi
    [[ "$dir" == "$WORKSPACE" ]] && break
    dir="$(dirname "$dir")"
  done
done

# Parents OUTSIDE the workspace ($HOME, $HOME/.karakos) also need traversal,
# but those are curated by hand exactly once per user — check, don't grant.
outer="$(dirname "$WORKSPACE")"
while [[ "$outer" != "/" ]]; do
  if ! sudo -n -u "$USER_NAME" test -x "$outer" 2>/dev/null; then
    echo "NOTE: $USER_NAME cannot traverse $outer — grant that by hand:" >&2
    echo "  setfacl -m u:${USER_NAME}:--x $outer" >&2
  fi
  outer="$(dirname "$outer")"
done

# 4. Prove the posture.
if [[ $AUDIT -eq 1 ]]; then
  "$WORKSPACE/bin/perms-audit.sh"
  rc=$?
  echo "perms-audit: exit $rc"
  exit $rc
fi
