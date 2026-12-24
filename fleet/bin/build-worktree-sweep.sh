#!/bin/bash
# build-worktree-sweep.sh — clean up build worktrees whose work is done.
#
# A build dispatch creates a worktree at:
#   ~/build-worktrees/<dispatch-id>/
#
# This sweeper removes worktrees in two cases:
#   1. The associated PR is merged or closed.
#   2. The worktree is older than BUILD_WORKTREE_MAX_AGE_DAYS (default 14)
#      AND has no detected open PR — covers the ad-hoc / abandoned case.
#
# Always non-destructive on dirty worktrees: if uncommitted changes exist, the
# worktree is logged and left alone. A human can pick up the loose work.
# Likewise, outside the PR-MERGED case, a worktree holding commits that no
# other branch or remote-tracking ref has is left alone (UNPUSHED): the age
# path would otherwise remove the only copy of that work.
#
# Runs nightly on the Pi (cc-nightly-hygiene.sh) and, since 2026-09-23, on the
# desktop crontab too, where builds and Agent worktrees actually live (Karakos
# review #34: 5.4 GB of merged-PR Agent worktrees had piled up there).
#
# Run via cron. Idempotent.

set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"
# shellcheck disable=SC1091
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/gh-auth.sh"
LOG_DIR="$HOME/.karakos/heartbeats"
LOG_FILE="$KARAKOS_HOME/logs/build-worktree-sweep.log"
MAX_AGE_DAYS="${BUILD_WORKTREE_MAX_AGE_DAYS:-14}"
# Harness-tree quiet window: a file modified within this many minutes means a
# subagent may still be working uncommitted-yet, so the tree is left alone.
HARNESS_QUIET_MIN="${BUILD_WORKTREE_HARNESS_QUIET_MIN:-180}"

WORKTREE_ROOTS=(
    "$HOME/build-worktrees"
    # Claude Code's own Agent(isolation:"worktree")/Workflow worktrees. Same
    # accumulation problem, same fix, so it
    # does not need a human. Same dirty-check and age fallback apply: a
    # harness worktree's branch is still a real git branch, `gh pr list
    # --head` finds its PR the same way regardless of naming convention.
    "$WORKSPACE/.claude/worktrees"
)

mkdir -p "$LOG_DIR" "$(dirname "$LOG_FILE")"

log() {
    echo "[$(TZ=America/Los_Angeles date +"%Y-%m-%d %H:%M:%S %Z")] $(sanitize_line "$1")" | tee -a "$LOG_FILE"
}

# KARAKOS AUDIT B1: two orphaned `next dev` servers were found running under
# worktrees this sweeper had already removed (cwd showed as deleted) — a
# clean `git status` says nothing about a process still using the directory.
# Scanning /proc's cwd symlinks is the same check `fuser`/`lsof` would do,
# without depending on either being installed.
has_live_process() {
    local target="$1" pid_dir pid cwd
    for pid_dir in /proc/[0-9]*; do
        pid="${pid_dir#/proc/}"
        cwd=$(readlink -e "/proc/$pid/cwd" 2>/dev/null) || continue
        case "$cwd" in
            "$target"|"$target"/*) return 0 ;;
        esac
    done
    return 1
}

# One fetch per run so "HEAD is on a remote-tracking ref" is judged against
# current refs. Failure is non-fatal (stale refs only make us keep more).
git_authed -C "$WORKSPACE" fetch origin --quiet >>"$LOG_FILE" 2>&1 || true

REMOVED=0
KEPT=0
DIRTY=0
BUSY=0
SKIPPED=0

for WORKTREE_ROOT in "${WORKTREE_ROOTS[@]}"; do
    if [ ! -d "$WORKTREE_ROOT" ]; then
        continue
    fi

    for wt in "$WORKTREE_ROOT"/*/; do
        [ -d "$wt" ] || continue
        wt_path="${wt%/}"
        wt_name=$(basename "$wt_path")

        if ! git -C "$wt_path" rev-parse --git-dir >/dev/null 2>&1; then
            log "SKIP $wt_name — not a git worktree"
            SKIPPED=$((SKIPPED + 1))
            continue
        fi

        if [ -n "$(git -C "$wt_path" status --porcelain 2>/dev/null)" ]; then
            DIRTY=$((DIRTY + 1))
            log "DIRTY $wt_name — has uncommitted changes, leaving alone"
            continue
        fi

        if has_live_process "$wt_path"; then
            BUSY=$((BUSY + 1))
            log "BUSY  $wt_name — a live process still has this dir as cwd, leaving alone"
            continue
        fi

        branch=$(git -C "$wt_path" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "HEAD")

        # The PR's head is the branch as pushed, which for a Claude Code Agent
        # worktree (local worktree-agent-*) is its upstream's name, not the
        # local one. And gh must run INSIDE the worktree: it resolves the repo
        # from the cwd's remote, and cron's cwd is $HOME, so before 2026-09-23
        # every lookup here found no repo and no PR.
        pr_head="$branch"
        upstream=$(git -C "$wt_path" rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null) || upstream=""
        if [ -n "$upstream" ]; then
            pr_head="${upstream#*/}"
        fi
        pr_state=""
        if [ "$branch" != "HEAD" ] && [ -n "$branch" ]; then
            pr_state=$(cd "$wt_path" && gh_authed pr list --head "$pr_head" --state all --json state --limit 1 --jq '.[0].state // empty' 2>/dev/null) || pr_state=""
        fi

        # Commits reachable from this worktree and from no other local branch
        # or remote-tracking ref. Not consulted for a MERGED PR (a squash merge
        # leaves the branch's own commits unique by design).
        unique_commits=0
        if [ "$branch" != "HEAD" ] && [ -n "$branch" ]; then
            unique_commits=$(git -C "$wt_path" rev-list --count HEAD --not --exclude="$branch" --branches --remotes 2>/dev/null) || unique_commits=0
        else
            unique_commits=$(git -C "$wt_path" rev-list --count HEAD --not --branches --remotes 2>/dev/null) || unique_commits=0
        fi

        # Source repo (the worktree's parent), resolved BEFORE removal — after
        # `worktree remove` the path is gone and the branch lives only there.
        # Removing the worktree without deleting its build/* branch is the
        # dispatch-collision leak (Mnemosyne P-1, 2026-08-29): the next
        # dispatch drawing the same id fails on branch-already-exists. 47
        # orphans repo-wide when this landed.
        src_repo=$(git -C "$wt_path" rev-parse --path-format=absolute --git-common-dir 2>/dev/null | sed 's|/\.git$||')

        delete_branch() {
            # build/* branches only — never anything a human named.
            case "$branch" in
                build/*)
                    tip=$(git -C "$src_repo" rev-parse --short "$branch" 2>/dev/null || echo "?")
                    if git -C "$src_repo" branch -D "$branch" >>"$LOG_FILE" 2>&1; then
                        log "BRANCH-DELETED $branch (tip was $tip, recoverable via reflog)"
                    else
                        log "WARNING: could not delete branch $branch in $src_repo"
                    fi
                    ;;
            esac
        }

        if [ "$pr_state" != "MERGED" ] && [ "${unique_commits:-0}" -gt 0 ]; then
            KEPT=$((KEPT + 1))
            log "UNPUSHED $wt_name — $unique_commits commit(s) on no other branch or remote (PR=${pr_state:-none}), leaving alone"
            continue
        fi

        case "$pr_state" in
            MERGED|CLOSED)
                if git -C "$wt_path" worktree remove "$wt_path" >>"$LOG_FILE" 2>&1; then
                    REMOVED=$((REMOVED + 1))
                    log "REMOVED $wt_name — PR was $pr_state (branch=$branch)"
                    delete_branch
                else
                    log "WARNING: failed to remove $wt_name (PR $pr_state) — try manual: git worktree remove $wt_path"
                fi
                continue
                ;;
            OPEN)
                KEPT=$((KEPT + 1))
                log "KEEP   $wt_name — PR is OPEN (branch=$branch)"
                continue
                ;;
            "")
                # No PR found. Harness trees get their own rule, then the
                # age check below.
                #
                # Claude Code harness worktrees sit on worktree-agent-<id>
                # branches that never get a PR: the subagent pushes its work
                # under a different branch name, or it merges via another
                # branch. Without this rule every clean young one was KEPT
                # until the 14-day fallback (2026-09-30: 52 trees / 26 GB had
                # piled up). Safe to remove when HEAD is already on origin
                # and nothing in the tree changed recently (live subagent).
                if [ "$WORKTREE_ROOT" = "$WORKSPACE/.claude/worktrees" ] \
                   && [ -n "$(git -C "$wt_path" branch -r --contains HEAD 2>/dev/null)" ] \
                   && [ -z "$(find "$wt_path" -path '*/node_modules' -prune -o -path '*/.git' -prune -o -type f -mmin "-$HARNESS_QUIET_MIN" -print -quit 2>/dev/null)" ]; then
                    if git -C "$wt_path" worktree remove "$wt_path" >>"$LOG_FILE" 2>&1; then
                        REMOVED=$((REMOVED + 1))
                        log "REMOVED $wt_name — HEAD already on origin, no PR (branch=$branch)"
                        case "$branch" in
                            worktree-agent-*)
                                if git -C "$src_repo" branch -D "$branch" >>"$LOG_FILE" 2>&1; then
                                    log "BRANCH-DELETED $branch (commits are on origin)"
                                else
                                    log "WARNING: could not delete branch $branch in $src_repo"
                                fi
                                ;;
                        esac
                    else
                        log "WARNING: failed to remove $wt_name (HEAD on origin, no PR) — try manual: git worktree remove $wt_path"
                    fi
                    continue
                fi
                ;;
        esac

        age_days=$(( ( $(date +%s) - $(stat -c %Y "$wt_path") ) / 86400 ))
        if [ "$age_days" -gt "$MAX_AGE_DAYS" ]; then
            if git -C "$wt_path" worktree remove "$wt_path" >>"$LOG_FILE" 2>&1; then
                REMOVED=$((REMOVED + 1))
                log "REMOVED $wt_name — age ${age_days}d > ${MAX_AGE_DAYS}d, no associated PR"
                delete_branch
            else
                log "WARNING: failed to remove $wt_name (aged out, no PR) — try manual: git worktree remove $wt_path"
            fi
        else
            KEPT=$((KEPT + 1))
            log "KEEP   $wt_name — age ${age_days}d, no PR yet"
        fi
    done
done

git -C "$WORKSPACE" worktree prune 2>>"$LOG_FILE"

log "Sweep done — removed=$REMOVED kept=$KEPT dirty=$DIRTY busy=$BUSY skipped=$SKIPPED"

# Heartbeat marker for sysmon
touch "$LOG_DIR/build-worktree-sweep" 2>/dev/null || true

exit 0
