#!/usr/bin/env bash
# clear-browser-lock.sh — free a wedged Playwright-MCP browser profile.
#
# Why this exists (2026-08-12): an overnight session that wants the Playwright
# MCP gets
#
#   Error: Browser is already in use for ~/.cache/ms-playwright/
#   mcp-chromium-<hash>, use --isolated to run multiple instances
#
# when a previous session died and left its Chromium holding the profile's
# singleton lock. Every dream-project night drives a browser, so this blocks
# real work, and the obvious tools do not fix it:
#
#   * `bin/safe-pkill.sh chromium` refuses, because the pattern matches the
#     shell issuing the kill (it excludes its own ancestry, correctly).
#   * `pkill -f` is blocked by the safety rail, also correctly.
#   * a plain `kill <pid>` on the browser leaves the zygote children alive and
#     the lock still held — which is exactly what happened tonight.
#
# So: kill only processes whose command line names the *profile directory*,
# never by the word "chromium", never anything in this script's own ancestry,
# then clear the stale singleton files.
#
# Usage:
#   bin/clear-browser-lock.sh              # clear every mcp-chromium-* profile
#   bin/clear-browser-lock.sh <substring>  # only profiles matching substring
#   bin/clear-browser-lock.sh --dry-run    # show what would be killed
#   bin/clear-browser-lock.sh --stale-only # remove orphaned lock files, never kill
#
# --stale-only (2026-08-13, friction M-2b) is the mode the PreToolUse hook runs
# before every mcp__playwright__browser_* call, so it is the one mode that fires
# unattended against a profile someone else may be using. It therefore has NO
# kill path at all: a profile with any live process holding it is skipped whole,
# and the only action available is unlinking singleton files that no process
# owns. "No-op against a live browser" is not a check inside the mode, it is the
# shape of the mode — there is no branch that could signal anything.
#
# Liveness is asked two ways and either one is enough to leave the profile
# alone: a process whose command line carries --user-data-dir=<profile>, and the
# pid encoded in the SingletonLock symlink target (<hostname>-<pid>), which
# survives to name its owner even when the cmdline match is somehow missed.
set -uo pipefail

CACHE="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
DRY=0
STALE_ONLY=0
FILTER=""
for a in "$@"; do
  case "$a" in
    --dry-run|-n) DRY=1 ;;
    --stale-only) STALE_ONLY=1 ;;
    *) FILTER="$a" ;;
  esac
done

# Everything from this process up to init is off limits.
ancestry() {
  local p=$$
  while [ "$p" -gt 1 ]; do
    echo "$p"
    p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
    [ -z "$p" ] && break
  done
}
# read loops, not mapfile — mapfile is bash 4 and the Mac leg is bash 3.2 (3ed3d95a)
SAFE=(); while IFS= read -r s; do SAFE+=("$s"); done < <(ancestry)
is_safe() { local q="$1"; for s in "${SAFE[@]}"; do [ "$q" = "$s" ] && return 0; done; return 1; }

# Chromium points SingletonLock at "<hostname>-<pid>". The hostname can itself
# contain dashes, so the pid is what follows the LAST one. Returns 0 (and the
# pid) only when that pid names a process that is actually alive; a dangling
# link, an unreadable target, or a dead pid all mean "no owner".
lock_owner_pid() {
  local link="$1/SingletonLock" target pid
  [ -L "$link" ] || return 1
  target=$(readlink "$link" 2>/dev/null) || return 1
  pid="${target##*-}"
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null || return 1
  echo "$pid"
}

shopt -s nullglob
profiles=("$CACHE"/mcp-chromium-*)
if [ ${#profiles[@]} -eq 0 ]; then
  echo "clear-browser-lock: no mcp-chromium-* profiles under $CACHE"
  exit 0
fi

total_killed=0
for prof in "${profiles[@]}"; do
  name=$(basename "$prof")
  [ -n "$FILTER" ] && [[ "$name" != *"$FILTER"* ]] && continue

  # match on the profile path, which only that browser's own processes carry
  pids=(); while IFS= read -r p; do pids+=("$p"); done < <(pgrep -f -- "--user-data-dir=$prof" 2>/dev/null)
  live=()
  for p in "${pids[@]}"; do is_safe "$p" || live+=("$p"); done

  if [ "$STALE_ONLY" = 1 ]; then
    if [ ${#live[@]} -gt 0 ]; then
      echo "clear-browser-lock: $name — in use by ${#live[@]} process(es), left alone"
      continue
    fi
    if owner=$(lock_owner_pid "$prof"); then
      echo "clear-browser-lock: $name — SingletonLock owned by live pid $owner, left alone"
      continue
    fi
    removed=0
    for f in SingletonLock SingletonSocket SingletonCookie; do
      if [ -e "$prof/$f" ] || [ -L "$prof/$f" ]; then
        if [ "$DRY" = 1 ]; then
          echo "clear-browser-lock: [dry-run] $name — would remove stale $f"
        else
          rm -f "$prof/$f" && echo "clear-browser-lock: $name — removed stale $f"
        fi
        removed=$(( removed + 1 ))
      fi
    done
    [ "$removed" = 0 ] && echo "clear-browser-lock: $name — no lock files, nothing to do"
    continue
  fi

  if [ ${#live[@]} -gt 0 ]; then
    if [ "$DRY" = 1 ]; then
      echo "clear-browser-lock: [dry-run] $name — would kill ${#live[@]}: ${live[*]}"
      continue
    fi
    kill -TERM "${live[@]}" 2>/dev/null
    for _ in 1 2 3 4 5 6; do
      sleep 0.5
      still=(); while IFS= read -r p; do still+=("$p"); done < <(pgrep -f -- "--user-data-dir=$prof" 2>/dev/null)
      remaining=()
      for p in "${still[@]}"; do is_safe "$p" || remaining+=("$p"); done
      [ ${#remaining[@]} -eq 0 ] && break
    done
    [ ${#remaining[@]} -gt 0 ] && kill -KILL "${remaining[@]}" 2>/dev/null
    sleep 0.5
    total_killed=$(( total_killed + ${#live[@]} ))
    echo "clear-browser-lock: $name — killed ${#live[@]} process(es)"
  fi

  [ "$DRY" = 1 ] && continue
  # the singleton files survive a crash and keep the lock on their own
  for f in SingletonLock SingletonSocket SingletonCookie; do
    [ -e "$prof/$f" ] || [ -L "$prof/$f" ] && rm -f "$prof/$f" && echo "clear-browser-lock: $name — removed stale $f"
  done
done

if [ "$DRY" = 1 ]; then
  echo "clear-browser-lock: dry run, nothing changed"
elif [ "$STALE_ONLY" = 1 ]; then
  echo "clear-browser-lock: stale-only sweep done (no processes signalled)."
else
  echo "clear-browser-lock: done ($total_killed process(es) killed). Retry the browser tool now."
fi
