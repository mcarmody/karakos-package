#!/usr/bin/env bash
# safe-pkill.sh — pkill -f that cannot kill the shell that called it.
#
#   safe-pkill.sh 'build2.py'          # signal TERM
#   safe-pkill.sh -9 'next-server'     # signal KILL
#   safe-pkill.sh -n 'foo.py'          # dry run: list what would be killed
#   safe-pkill.sh --any 'foo.py'       # also signal processes that are not yours
#
# SCOPE (NIENNA N-2026-11-01-157): by default only YOUR processes are signalled:
# descendants of your own claude session whose cwd is inside your cwd. A pattern
# like 'pytest -q' also matches a parallel reviewer's run; a pattern is not an
# identity. Others are listed as "spared (not yours)" and left alone. Kill your
# own runs by PID ($!) where you can; use --any only for a deliberate sweep.
#
# WHY THIS EXISTS (2026-07-31): `pkill -f build2.py` run from a Bash tool call
# whose own command line contained the string "build2.py" matched the calling
# shell and killed it mid-command — the heredoc that was supposed to run next
# never ran, and the call came back as a bare "exit code 144" with no
# explanation. `pkill -f` matches the FULL command line of every process,
# including the one issuing the kill and every ancestor of it. Any wrapper,
# agent harness, or `bash -c "... pkill -f X ..."` is therefore a candidate
# victim of its own pattern.
#
# This script walks up from itself to PID 1 and refuses to signal anything in
# its own ancestry, plus the tool-harness processes that would take the session
# down with them.
#
# WHAT IT DOES NOT DO. It protects the CALLER'S OWN ancestry, not every shell
# on the box. Verified 2026-07-31: a pattern of 'sleep 407' still killed a
# LEFTOVER `bash -c` from an earlier tool call whose command line happened to
# contain that string. Sibling shells, other agents' sessions, and any
# unrelated process that genuinely matches are all still fair game — that is
# the caller's problem, which is what `-n` is for. Run the dry run first when
# the pattern is at all common.
#
# It is also no substitute for a port-scoped kill: `pkill -f next-server`
# matches a live server and will take production down. Use
# `fuser -k <port>/tcp` for that, always.

set -uo pipefail

# --selftest — the negative control. This script's entire value is a refusal:
# it must decline to signal its own caller. A refusal is the one behaviour you
# cannot confirm by watching it work, because "nothing was killed" is also what
# a completely broken pattern match looks like. So the ancestry test below first
# proves the pattern is live (pgrep finds the wrapper) and only then asserts
# safe-pkill leaves it alone — otherwise the check passes for free.
# Exit 0 = the guard holds. Exit 2 = it does not, and the 7/31 self-kill is back.
if [[ "${1:-}" == "--selftest" ]]; then
  SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  fails=0
  vpid=""
  trap '[[ -n "$vpid" ]] && kill -9 "$vpid" 2>/dev/null' EXIT
  ok()     { echo "  ok    $1"; }
  broken() { echo "  BROKEN $1" >&2; fails=$((fails+1)); }

  echo "── safe-pkill --selftest ──"

  # 1. Ancestry. Reproduces 2026-07-31 exactly: a shell whose own command line
  #    contains the pattern it is about to hunt. `pkill -f` killed that shell;
  #    this must not. Two assertions, because either alone is satisfiable by a
  #    no-op — the pattern must MATCH the wrapper, and be SPARED anyway.
  TOK="selftest-canary-$$-ancestry"
  out=$(bash -c "pgrep -cf -- '$TOK'; \"$SELF\" -n -- '$TOK'" 2>&1)
  hits=$(head -1 <<<"$out")
  if [[ "${hits:-0}" -lt 1 ]]; then
    broken "ancestry test is vacuous — pgrep matched nothing, so sparing it proves nothing"
  elif grep -q "nothing to kill" <<<"$out"; then
    ok "spares a caller whose own command line matches ($hits live match(es))"
  else
    broken "WOULD KILL ITS OWN CALLER — $(grep 'would kill' <<<"$out" | tr '\n' ' ')"
  fi

  # 2. Harness. Killing the agent server or the claude process ends the session
  #    that issued the kill. Skipped loudly when none are running: a check that
  #    reports success when it could not run is the failure mode, not the pass.
  harness=$(pgrep -f 'claude --' 2>/dev/null | tr '\n' ' ')
  if [[ -z "${harness// /}" ]]; then
    echo "  SKIP  harness exclusion — no 'claude --' process live to test against"
  else
    out=$("$SELF" -n 'claude --' 2>&1)
    leaked=""
    for h in $harness; do grep -qE "would kill [^ ]+ $h " <<<"$out" && leaked="$leaked $h"; done
    [[ -z "$leaked" ]] && ok "spares the harness (${harness% })" \
                       || broken "would kill harness pid(s):$leaked"
  fi

  # 3. Dry run must not signal. A -n that kills makes the documented "run the
  #    dry run first when the pattern is common" advice actively dangerous.
  TOK="selftest-canary-$$-dry"
  bash -c "exec -a $TOK sleep 600" & vpid=$!
  sleep 0.3
  out=$("$SELF" -n "$TOK" 2>&1); rc=$?
  if [[ "$rc" -ne 0 ]] || ! grep -q "would kill" <<<"$out"; then
    broken "dry run did not find a live victim (exit $rc): $out"
  elif kill -0 "$vpid" 2>/dev/null; then
    ok "dry run reports without signalling"
  else
    broken "dry run KILLED the victim"
  fi

  # 4. ...and a real run must actually signal, or every check above is a gate
  #    around a script that does nothing at all.
  if kill -0 "$vpid" 2>/dev/null; then
    "$SELF" "$TOK" >/dev/null 2>&1
    for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$vpid" 2>/dev/null || break; sleep 0.2; done
    kill -0 "$vpid" 2>/dev/null && broken "real run failed to kill a legitimate victim" \
                                || { ok "real run kills a legitimate victim"; vpid=""; }
  fi

  # 4b. Foreign guard: a matching process outside our cwd must be spared unless
  #     --any. Launched via setsid so it is not our descendant either.
  TOK="selftest-canary-$$-foreign"
  fd=$(mktemp -d) 
  (cd "$fd" && setsid bash -c "exec -a $TOK sleep 600" >/dev/null 2>&1 &)
  sleep 0.3
  fpid=$(pgrep -f -- "$TOK" | head -1)
  if [[ -z "$fpid" ]]; then
    broken "foreign canary did not start"
  else
    "$SELF" "$TOK" >/dev/null 2>&1
    if kill -0 "$fpid" 2>/dev/null; then ok "spares a process that is not ours"; else broken "KILLED a foreign process"; fi
    "$SELF" --any "$TOK" >/dev/null 2>&1; sleep 0.3
    kill -0 "$fpid" 2>/dev/null && { broken "--any did not kill"; kill -9 "$fpid"; } || ok "--any overrides"
  fi
  rmdir "$fd" 2>/dev/null

  # 5. No match is exit 1, and a missing pattern is exit 2 — never 0. A caller
  #    that branches on success must not read "I killed nothing" as "done".
  "$SELF" -n "selftest-canary-$$-absent" >/dev/null 2>&1
  [[ $? -eq 1 ]] && ok "no match exits 1" || broken "no match did not exit 1"
  "$SELF" >/dev/null 2>&1
  [[ $? -eq 2 ]] && ok "missing pattern exits 2" || broken "missing pattern did not exit 2"

  echo
  if [[ "$fails" -eq 0 ]]; then echo "PASS  safe-pkill refuses what it must"; exit 0; fi
  echo "FAIL  $fails self-test(s) broken — do not trust this guard" >&2
  exit 2
fi

SIG="-TERM"
DRY=0
ANY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -n|--dry-run) DRY=1; shift ;;
    --any) ANY=1; shift ;;
    -[0-9]*|-[A-Z]*) SIG="$1"; shift ;;
    --) shift; break ;;
    *) break ;;
  esac
done

PATTERN="${1:-}"
if [[ -z "$PATTERN" ]]; then
  echo "usage: safe-pkill.sh [-n] [-SIGNAL] <pattern>" >&2
  exit 2
fi

# every process from here up to init is off limits
protected=""
p=$$
while [[ -n "$p" && "$p" != "0" && "$p" != "1" ]]; do
  protected="$protected $p"
  p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
done

# ... and so are the harness processes whose death ends the session
for extra in $(pgrep -f 'claude --' 2>/dev/null) \
             $(pgrep -x 'amos_supervisor.py' 2>/dev/null); do
  protected="$protected $extra"
done

# the caller's session root: nearest claude ancestor (empty = no session scoping)
sroot=""
for p in $protected; do
  if [[ "$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null)" =~ (^|/)claude[\ ] ]]; then sroot="$p"; break; fi
done
mycwd=$(pwd -P)

is_mine() {  # $1 pid: descendant of sroot and cwd inside ours
  local q="$1" c
  if [[ -n "$sroot" ]]; then
    while [[ -n "$q" && "$q" != "0" && "$q" != "1" && "$q" != "$sroot" ]]; do
      q=$(ps -o ppid= -p "$q" 2>/dev/null | tr -d ' ')
    done
    [[ "$q" == "$sroot" ]] || return 1
  fi
  c=$(readlink "/proc/$1/cwd" 2>/dev/null) || return 1
  [[ "$c" == "$mycwd" || "$c" == "$mycwd"/* ]]
}

victims=""
spared=""
for pid in $(pgrep -f -- "$PATTERN" 2>/dev/null); do
  skip=0
  for safe in $protected; do
    [[ "$pid" == "$safe" ]] && skip=1 && break
  done
  [[ $skip -eq 1 ]] && continue
  # pgrep's own subshell can appear and exit between listing and signalling
  [[ -r "/proc/$pid/cmdline" ]] || continue
  if [[ $ANY -eq 0 ]] && ! is_mine "$pid"; then spared="$spared $pid"; continue; fi
  victims="$victims $pid"
done

for pid in $spared; do
  echo "spared (not yours) $pid  $(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-90)" >&2
done

victims="${victims# }"
if [[ -z "$victims" ]]; then
  echo "safe-pkill: nothing to kill for '$PATTERN' (self, ancestors${spared:+, ${spared# } not yours} excluded)"
  exit 1
fi

for pid in $victims; do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-90)
  if [[ $DRY -eq 1 ]]; then
    echo "would kill $SIG $pid  $cmd"
  else
    kill "$SIG" "$pid" 2>/dev/null && echo "killed $SIG $pid  $cmd"
  fi
done
