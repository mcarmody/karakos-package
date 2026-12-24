#!/usr/bin/env bash
# hook-liveness.sh — assert each PreToolUse hook script can actually be
# spawned and run to completion. Distinct from whether its verdict is
# correct: bin/verify-gates.sh already proves a gate can DENY when it
# should; this proves the process behind that verdict can start at all.
#
# On some hosts PreToolUse hooks can fail to execute at all
# (`/bin/sh: 1: Cannot fork`, or `python3: can't open
# file ...: [Errno 1] Operation not permitted`), for example under load or on a
# network-mounted
# workspace. The harness fails CLOSED on either shape: the tool call is
# denied with only the hook-error string as output, no diagnostics, and no
# way for the agent (or a human reading the transcript) to tell "the gate
# said no" from "the gate never ran." Under memory/IO pressure an agent
# cannot Read a file or run `uptime` — exactly the diagnostics it would
# need to notice the pressure it is under.
#
# This does NOT reproduce fork/IO exhaustion on demand (that is
# environmental, not something a selftest fixture can force reliably) —
# it proves the DETECTOR works: point it at a hook that cannot even be
# opened, and confirm that registers as a liveness failure rather than a
# silent pass.
#
# Usage:  bin/hook-liveness.sh [--quiet]
#         bin/hook-liveness.sh --selftest
# Exit:   0 every hook ran to completion · 1 a hook failed to execute
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"
WS="${WS:-$KARAKOS_HOME}"
LOG="$WS/logs/hook-exec-failures.jsonl"
QUIET=0

# Generic PreToolUse payload. Every hook below follows the same
# defensive shape verified by reading each one 2026-09-02 (P-2 fix):
# check tool_name/tool_input, no-op and exit 0 if the shape does not
# match what that hook acts on. A bare `true` Bash call never reaches any
# hook's write/mutate/deny path, so this is safe to fire for real.
PAYLOAD='{"tool_name":"Bash","tool_input":{"command":"true"},"cwd":"/tmp","session_id":"hook-liveness-check"}'

# The PreToolUse hooks wired in every agents/*/.claude/settings.json (all
# eight legs wire the same five python hooks — verified 2026-09-02), plus
# the two global user hooks below. The remaining global PreToolUse
# entries are jq one-liners / a shell script scoped to playwright tools,
# not python hooks, so they are out of this check's reach by design.
# The list is deliberately not auto-discovered out of settings.json,
# same reasoning bin/verify-gates.sh's GATES array gives for staying a
# hand-maintained registry rather than a scan.
HOOKS=(
  "$WS/projects/pty-supervisor/hooks/pre_tool_use.py"
  "$WS/projects/pty-supervisor/hooks/resolve_symlink_edit.py"
  "$WS/projects/pty-supervisor/hooks/resolve_workspace_paths.py"
  "$WS/projects/pty-supervisor/hooks/block_heavy_build.py"
  "$WS/projects/pty-supervisor/hooks/block_bare_ssh.py"
  # Global (~/.claude/settings.json, household user) PreToolUse Bash hooks —
  # wired for every leg that runs as that user, on top of the per-leg five
  # above; both take the same
  # synthetic Bash payload and emit nothing on a non-matching command.
  "$WS/projects/pty-supervisor/hooks/bash_safety_rails.py"
  "$WS/projects/pty-supervisor/hooks/raise_bash_timeout.py"
)

say() { [ "$QUIET" -eq 1 ] || printf '%s\n' "$*"; }

_log_failure() {
  local hook="$1" detail="$2"
  mkdir -p "$(dirname "$LOG")" 2>/dev/null || return 0
  python3 - "$LOG" "$hook" "$detail" <<'PY' 2>/dev/null || true
import json, sys, time
log, hook, detail = sys.argv[1], sys.argv[2], sys.argv[3]
with open(log, "a") as f:
    f.write(json.dumps({"ts": time.time(), "hook": hook, "detail": detail[:2000]}) + "\n")
PY
}

check_one() {
  local hook="$1"
  local out rc
  if [ ! -r "$hook" ]; then
    echo "NOT-RUNNABLE $hook — not readable (permissions/mount problem, not a verdict)" >&2
    _log_failure "$hook" "not readable at check time"
    return 1
  fi
  out=$(printf '%s' "$PAYLOAD" | timeout 8 python3 "$hook" 2>&1)
  rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "DEAD  $hook (exit $rc) — did not run to completion" >&2
    printf '%s\n' "$out" | sed 's/^/      | /' >&2
    _log_failure "$hook" "exit $rc: $out"
    return 1
  fi
  return 0
}

if [ "${1:-}" = "--selftest" ]; then
  # Exit 0 = the detector holds: it must flag a hook that cannot be opened
  # or that dies mid-run, and it must NOT flag a real, healthy hook — same
  # "control on the control" shape as skill-manifest-lint.py's fifth case.
  fails=0
  ok()     { echo "  ok    $1"; }
  broken() { echo "  BROKEN $1" >&2; fails=$((fails + 1)); }

  echo "── hook-liveness.sh --selftest ──"

  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT

  # 1. A healthy hook passes. A local fixture, not a real HOOKS[] entry —
  #    the real ones live on the sshfs-mounted workspace this script exists
  #    to catch flakiness on, and a selftest that can fail because of the
  #    exact condition under test is not a selftest.
  cat > "$TMP/healthy.py" <<'PY'
#!/usr/bin/env python3
import json, sys
try:
    json.load(sys.stdin)
except Exception:
    pass
PY
  chmod +x "$TMP/healthy.py"
  if check_one "$TMP/healthy.py" >/dev/null 2>&1; then
    ok "a healthy hook is detected as alive"
  else
    broken "a known-healthy hook was flagged dead — false positive"
  fi

  # 2. A hook that cannot even be opened (chmod 000) is flagged, not
  #    silently skipped. This is the exact EPERM/Cannot-fork shape P-2
  #    is about — the fixture forces the "can't open" case deterministically.
  cat > "$TMP/unreadable.py" <<'PY'
#!/usr/bin/env python3
print("should never run")
PY
  chmod 000 "$TMP/unreadable.py"
  if check_one "$TMP/unreadable.py" >/dev/null 2>&1; then
    broken "an unreadable hook was NOT flagged — the detector missed it"
  else
    ok "an unreadable hook is flagged DEAD"
  fi
  chmod 700 "$TMP/unreadable.py"  # so mktemp -d cleanup can remove it

  # 3. A hook that starts but raises/exits nonzero is flagged.
  cat > "$TMP/broken.py" <<'PY'
#!/usr/bin/env python3
import sys
sys.exit(1)
PY
  chmod +x "$TMP/broken.py"
  if check_one "$TMP/broken.py" >/dev/null 2>&1; then
    broken "a nonzero-exit hook was NOT flagged"
  else
    ok "a hook that exits nonzero is flagged DEAD"
  fi

  # 4. A hook that hangs is caught by the timeout, not left to hang the
  #    check itself.
  cat > "$TMP/hangs.py" <<'PY'
#!/usr/bin/env python3
import time
time.sleep(60)
PY
  chmod +x "$TMP/hangs.py"
  start=$(date +%s)
  check_one "$TMP/hangs.py" >/dev/null 2>&1
  hang_rc=$?
  elapsed=$(( $(date +%s) - start ))
  if [ "$hang_rc" -ne 0 ] && [ "$elapsed" -lt 20 ]; then
    ok "a hanging hook is caught by the timeout (${elapsed}s), not left to hang"
  else
    broken "hang case (rc=$hang_rc elapsed=${elapsed}s)"
  fi

  if [ "$fails" -gt 0 ]; then
    echo "hook-liveness.sh --selftest: $fails check(s) BROKEN" >&2
    exit 2
  fi
  echo "hook-liveness.sh --selftest: all checks pass"
  exit 0
fi

say "── hook-liveness $(date -Is) ──"
fails=0
for hook in "${HOOKS[@]}"; do
  if check_one "$hook"; then
    say "  ok    ${hook##*/}"
  else
    fails=$((fails + 1))
  fi
done

say ""
if [ "$fails" -eq 0 ]; then
  say "PASS  every wired hook ran to completion"
  exit 0
fi
echo "FAIL  $fails hook(s) did not run — see $LOG" >&2
exit 1
