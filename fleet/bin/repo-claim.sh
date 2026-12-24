#!/bin/bash
# One agent per working tree.
#
# Why: two Amos sessions once worked the same repo at the same time, both on the
# same task. Session A read a source file, session B
# rewrote it seconds later, session A staged the file it had already
# read and committed B's newer version under A's message. Then B ran a blanket
# `git add` and committed A's in-flight work under B's message. Nothing
# was lost (the suite stayed green and every hunk survived) but three commit
# messages now describe files they did not touch, and `git blame` on that range
# is a lie. It is luck that it was only messages: the same race one minute
# earlier would have committed a half-written file.
#
# `reference_shared_repo_checkouts` has documented "repos/* trees are mutated
# by concurrent sessions" for weeks. Knowing it did not help, because nothing
# was looking at the moment it mattered. This is the thing that looks.
#
# The claim is advisory and cheap: a JSON file naming the session that holds
# the tree. It dies with its process, so a crashed or killed session cannot
# wedge a repo shut. `repo-freshness.sh` takes a claim on every OK, which means
# the mandatory pre-build step already does this and no agent has to remember
# anything.
#
# A live claude session's claim does not expire — see `read_claim`. Only the
# fallback claims taken by cron jobs and plain shells age out.
#
# Usage:  bin/repo-claim.sh check   <repo>   # 0 free or mine · 1 held by another
#         bin/repo-claim.sh take    <repo>   # claim it; 1 if someone else holds it
#         bin/repo-claim.sh release <repo>   # drop my claim (no-op if not mine)
#         bin/repo-claim.sh list             # every live claim
#
# Exit: 0 ok · 1 held by another live session · 2 usage / resolution error
#
# Env:  REPO_CLAIM_TTL_MIN=90   minutes before a NON-claude claim (cron, a bare
#                              shell) is treated as abandoned. Claims held by a
#                              live claude session never expire.

set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WS="$KARAKOS_HOME"
CLAIM_DIR="$WS/state/repo-claims"
TTL_MIN="${REPO_CLAIM_TTL_MIN:-90}"

usage() {
  echo "usage: $(basename "$0") check|take|release <repo> | list" >&2
  exit 2
}

# The PID that outlives this script: the nearest `claude` ancestor. A bash
# subshell's PID is worthless here — it exits the instant the claim is written,
# and every liveness check would then read the claim as abandoned.
session_pid() {
  local pid=$PPID comm
  for _ in 1 2 3 4 5 6 7 8; do
    [ -z "$pid" ] || [ "$pid" -le 1 ] 2>/dev/null && break
    comm=$(ps -o comm= -p "$pid" 2>/dev/null | tr -d ' ')
    if [ "$comm" = "claude" ]; then
      echo "$pid"
      return 0
    fi
    pid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
  done
  # Not under a claude session (cron, a shell, a test). Claim as ourselves —
  # short-lived, so it expires on its own and blocks nobody for long.
  echo "$PPID"
}

resolve_name() {
  local arg="$1" path
  if [ -x "$WS/bin/repo-path.sh" ]; then
    path=$("$WS/bin/repo-path.sh" "$arg" 2>/dev/null)
  fi
  [ -n "${path:-}" ] || path="$arg"
  basename "$path"
}

alive() {
  local pid="$1"
  [ -n "$pid" ] || return 1
  # /proc, not `kill -0`. `kill -0` on a live process owned by another user
  # returns EPERM, which bash reports as failure — so the guard would read a
  # perfectly live holder as dead and hand out the tree twice. That is the
  # exact bug this script exists to prevent, and it fires silently.
  [ -d "/proc/$pid" ] && return 0
  kill -0 "$pid" 2>/dev/null
}

# True when the PID is a live claude session, as opposed to a `session_pid`
# fallback claim from cron or a plain shell. Read from /proc so it agrees with
# `alive` on processes owned by another user.
is_claude() {
  local pid="$1" comm
  [ -n "$pid" ] || return 1
  comm=$(cat "/proc/$pid/comm" 2>/dev/null) \
    || comm=$(ps -o comm= -p "$pid" 2>/dev/null | tr -d ' ')
  [ "$comm" = "claude" ]
}

# Prints "pid<TAB>agent<TAB>since" for a live claim, nothing if free/expired.
read_claim() {
  local file="$1" pid agent since age_min
  [ -f "$file" ] || return 1

  pid=$(sed -n 's/.*"pid":[[:space:]]*\([0-9]*\).*/\1/p' "$file" | head -1)
  agent=$(sed -n 's/.*"agent":[[:space:]]*"\([^"]*\)".*/\1/p' "$file" | head -1)
  since=$(sed -n 's/.*"since":[[:space:]]*"\([^"]*\)".*/\1/p' "$file" | head -1)

  alive "$pid" || return 1

  # A claim older than the current boot cannot belong to the process now
  # holding its PID, no matter what `alive`/`is_claude` say: the box was
  # rebooted, so whatever made the claim is dead, and Linux recycles PIDs —
  # an unrelated new process can start up and inherit the exact number.
  # Caught live 2026-08-16: system booted 09:59:47, and a claim from
  # 2026-08-15T17:36:30 (the prior boot) was still reading as held by a
  # brand-new, unrelated `claude` session that happened to land on the same
  # PID, wedging shared repos shut with no expiry to rescue it.
  if [ -n "$since" ]; then
    local since_s boot_s
    since_s=$(date -d "$since" +%s 2>/dev/null) || since_s=""
    boot_s=$(awk '/^btime/{print $2}' /proc/stat 2>/dev/null)
    if [ -n "$since_s" ] && [ -n "$boot_s" ] && [ "$since_s" -lt "$boot_s" ]; then
      return 1
    fi
  fi

  # Expiry does NOT apply to a live claude session. It used to, and it was
  # reaping exactly the sessions worth protecting: a build takes its claim on
  # the one up-front freshness check and then works for hours without
  # re-checking, so the claim ages while the session is at its busiest. Once,
  # `check` returned free for a repo while a claude session hours into its
  # build was still committing into that
  # tree. The guard had rebuilt the collision it was written to prevent,
  # and reported success doing it.
  #
  # Refusing a tree that turns out to be free costs one worktree. Handing out
  # a tree that is busy costs commit history, and possibly a half-written file.
  # The anti-wedge property does not need the clock: a crashed or killed
  # session is reaped by the liveness check above, immediately. `release` and
  # NO_CLAIM=1 remain the escape hatches for a claim that is genuinely stuck.
  #
  # TTL still governs the fallback claims from `session_pid` — cron jobs and
  # plain shells claiming under a short-lived PID, where a recycled PID would
  # otherwise read as live indefinitely.
  if [ -n "$since" ] && ! is_claude "$pid"; then
    local since_s now_s
    since_s=$(date -d "$since" +%s 2>/dev/null) || since_s=""
    now_s=$(date +%s)
    if [ -n "$since_s" ]; then
      age_min=$(( (now_s - since_s) / 60 ))
      [ "$age_min" -ge "$TTL_MIN" ] && return 1
    fi
  fi

  printf '%s\t%s\t%s\n' "$pid" "${agent:-unknown}" "${since:-unknown}"
}

[ $# -ge 1 ] || usage
action="$1"

if [ "$action" = "list" ]; then
  found=0
  for file in "$CLAIM_DIR"/*.json; do
    [ -e "$file" ] || continue
    if info=$(read_claim "$file"); then
      found=1
      printf '%-24s held by pid %s (%s) since %s\n' \
        "$(basename "$file" .json)" $(echo "$info" | tr '\t' ' ')
    fi
  done
  [ "$found" -eq 0 ] && echo "no live claims"
  exit 0
fi

[ $# -ge 2 ] || usage
name=$(resolve_name "$2")
file="$CLAIM_DIR/$name.json"
me=$(session_pid)

mkdir -p "$CLAIM_DIR"

case "$action" in
  check|take)
    if info=$(read_claim "$file"); then
      holder=$(echo "$info" | cut -f1)
      if [ "$holder" != "$me" ]; then
        echo "BUSY  $name — held by pid $holder ($(echo "$info" | cut -f2)) since $(echo "$info" | cut -f3)"
        echo "  Another live session is working this tree. Committing here will"
        echo "  interleave with theirs — your \`git add\` will stage their files."
        echo "  Work somewhere else, or take a worktree: skills/worktree-setup."
        exit 1
      fi
    fi
    if [ "$action" = "take" ]; then
      # Written whole then moved, so a reader never sees half a claim.
      tmp="$file.$$"
      printf '{"repo":"%s","pid":%s,"agent":"%s","since":"%s"}\n' \
        "$name" "$me" "${AGENT_NAME:-amos}" "$(date -Iseconds)" > "$tmp"
      mv -f "$tmp" "$file"
    fi
    exit 0
    ;;
  release)
    if info=$(read_claim "$file"); then
      [ "$(echo "$info" | cut -f1)" = "$me" ] && rm -f "$file"
    else
      rm -f "$file"
    fi
    exit 0
    ;;
  *)
    usage
    ;;
esac
