#!/bin/bash
# Taskboard update wrapper — sets a task's status on the Obsidian board.
#
# Called by invoke-build.sh, invoke-task.sh and invoke-herald-task.sh to move a
# card as a build progresses (in-progress -> in-review / blocked).
#
# History: this used to shell out to `mcp taskboard update ...`. No such CLI has
# ever existed on this box, so the call died with "mcp: command not found"
# (exit 127) on every single invocation. All three callers wrap it in
# `|| log "WARNING: Taskboard update failed"; Continuing.`, so the breakage was
# silent and permanent — the board simply never moved, and cards for shipped
# work stayed on `ready` indefinitely, with repeated warnings and cards still
# marked `ready` while their PRs were already open.
#
# It now calls lib/taskboard.py (the same module the MCP taskboard tool uses)
# directly, so there is no CLI to be missing.
#
# Usage: taskboard-update.sh <task_id|title> <status>
# Exit:  0 = updated, 2 = no such task on the board, 1 = usage/internal error.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

if [ $# -ne 2 ]; then
    echo "ERROR: Usage: taskboard-update.sh <task_id|title> <status>" >&2
    exit 1
fi

TASK_ID="$1"
STATUS="$2"

# On a read-only vault mirror (every host but the Pi), a local write lands in
# the mirror and is silently discarded by the next mirror-pi-vault.sh pull.
# Found 2026-11-09: 53 desktop updates never reached the Pi. Run it there.
if [ -f "$HOME/.karakos/vault/READ-ONLY-MIRROR.md" ]; then
    exec ssh -o BatchMode=yes -o ConnectTimeout=10 pi \
        "\$HOME/.karakos/workspace/bin/taskboard-update.sh $(printf '%q' "$TASK_ID") $(printf '%q' "$STATUS")"
fi
WORKSPACE="${WORKSPACE:-$KARAKOS_HOME}"

TASK_ID="$TASK_ID" STATUS="$STATUS" WORKSPACE="$WORKSPACE" python3 - <<'PY'
import os
import sys

workspace = os.environ["WORKSPACE"]
sys.path.insert(0, os.path.join(workspace, "lib"))

import taskboard

task_id = os.environ["TASK_ID"]
status = os.environ["STATUS"]

if status not in taskboard.VALID_STATUSES:
    print(
        "ERROR: invalid status %r (valid: %s)" % (status, ", ".join(taskboard.VALID_STATUSES)),
        file=sys.stderr,
    )
    sys.exit(1)

# An 8-hex id resolves by id; anything else (a title, or a foreign ref like
# "other-repo#123") is tried as a title. A foreign ref legitimately has no card —
# that is exit 2, "nothing to update", not a broken tool.
is_id = len(task_id) == 8 and all(c in "0123456789abcdef" for c in task_id.lower())
kwargs = {"task_id": task_id} if is_id else {"title": task_id}

try:
    result = taskboard.update_task(status=status, **kwargs)
except Exception as exc:  # noqa: BLE001 - wrapper reports, caller decides
    print("ERROR: taskboard update failed: %s" % exc, file=sys.stderr)
    sys.exit(1)

if not result:
    print("ERROR: no task on the board matching %r" % task_id, file=sys.stderr)
    sys.exit(2)

print("Taskboard: %s -> %s" % (task_id, status))
PY
