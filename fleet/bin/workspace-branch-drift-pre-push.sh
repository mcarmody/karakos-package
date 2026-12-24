#!/bin/bash
# pre-push: refuse a push that would report success while leaving HEAD behind.
#
# 2026-08-26 10:10, during a heartbeat. The session opened on master. A
# CONCURRENT session created and checked out `fix/claude-md-gh-scopes-stale`
# in the SAME shared checkout, mid-session. Two commits then landed on that
# branch instead of master.
#
# What makes this worth a mechanism rather than more vigilance is how it
# reported. `git push origin master` printed
#
#     = [up to date]      master -> master
#
# and exited 0 — truthfully, because it pushes the local BRANCH master, which
# was untouched and genuinely up to date. It does not push HEAD. Meanwhile
# `git log --oneline` follows HEAD and showed the two commits sitting right
# there, looking committed and pushed. Every ordinary check looked clean. The
# drift was caught only because
#
#     git rev-list --left-right --count origin/master...HEAD
#
# said "0 2" in the same breath.
#
# That is the same failure family as the silent rg/grep kill (exit 143 reads as
# "no matches") and the confident build report with no PR: exit 0 plus plausible
# output, describing work that did not happen. Those are the expensive ones,
# because nothing prompts you to look.
#
# bin/repo-claim.sh and the repo-claim pre-commit hook cover repos/* ONLY. The
# workspace root — where cron, tasks/tonight.md, bin/ and every skill live — had
# no claim and no branch guard at all. This is the branch guard.
#
# It is deliberately NOT a claim. The root is touched constantly by cron and by
# every agent; a hard BUSY here would wedge far more than it protects. A branch
# is a per-push question with a cheap correct answer, so it can be enforced
# without serializing anything.
#
# Fails OPEN on every internal error, same reasoning as repo-claim-pre-commit:
# a guard against a rare race must never become a common reason pushes stop
# working. The only exit 1 is a positively-identified drift.
#
# Escape hatches: WORKSPACE_ALLOW_DRIFT=1, or `git push --no-verify`.

# No `set -e`: fail-open is the design. An unexpected non-zero from any probe
# below must not become a refused push.
set -u

WS="${OPENCLAW_WORKSPACE:-$HOME/.karakos/workspace}"

[ -n "${WORKSPACE_ALLOW_DRIFT:-}" ] && exit 0

# Linked worktrees are EXEMPT, and here that is load-bearing twice over. They
# share the parent's .git/hooks, and the documented recovery from this very bug
# is "add a detached worktree at master, cherry-pick, push" — so guarding
# worktrees would refuse the fix for the thing it is guarding against.
git_dir=$(git rev-parse --absolute-git-dir 2>/dev/null) || exit 0
common_dir=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || exit 0
[ "$git_dir" = "$common_dir" ] || exit 0

toplevel=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
[ "$toplevel" = "$WS" ] || exit 0

# Detached HEAD in the main checkout is a deliberate advanced move, not the
# accident this guards. Nothing to compare a branch against, so stand down.
head_branch=$(git symbolic-ref --quiet --short HEAD 2>/dev/null) || exit 0
[ -n "$head_branch" ] || exit 0

# stdin: <local ref> <local sha> <remote ref> <remote sha>, one line per ref.
zero='0000000000000000000000000000000000000000'
pushed_shas=''
pushed_names=''
saw_ref=''       # at least one non-delete ref line arrived on stdin
saw_branch=''    # ...and at least one of them was refs/heads/*
while read -r local_ref local_sha remote_ref remote_sha; do
  [ -n "${local_ref:-}" ] || continue
  # A delete (all-zero local sha) pushes nothing and cannot strand HEAD.
  case "$local_sha" in ''|"$zero"|0000000*) continue ;; esac
  # `git push origin HEAD` (bin/lib/persona-job.sh, Mnemosyne's job push) hands
  # us local_ref "HEAD", not refs/heads/<branch>. It delivers HEAD itself, so
  # nothing can be stranded. Until 2026-10-04 this fell into the "other refs"
  # branch below and every such push was refused as "carries nothing".
  [ "$local_ref" = "HEAD" ] && exit 0
  saw_ref=1
  case "$local_ref" in
    refs/heads/*)
      saw_branch=1
      name=${local_ref#refs/heads/}
      # HEAD's own branch is going up. Nothing can be stranded — done.
      [ "$name" = "$head_branch" ] && exit 0
      pushed_names="$pushed_names $name"
      pushed_shas="$pushed_shas $local_sha"
      ;;
    *)
      # Tags and other refs say nothing about branch drift.
      continue
      ;;
  esac
done

# A push that named refs, none of them branches (tags, refs/remotes/*, ...), is
# a deliberate explicit-refspec push, not the `git push origin master` accident.
# bin/push-origin-master-to-pi.sh pushes refs/remotes/origin/master:
# refs/remotes/origin/master to the Pi; stdin then has one non-branch line, which
# used to leave pushed_shas empty and get treated like the EMPTY-stdin case below,
# so cron was refused whenever HEAD was ahead of origin (2026-10-04 04:01-04:16
# PT, "This push carries: nothing"). Truly empty stdin is NOT this case.
if [ -n "$saw_ref" ] && [ -z "$saw_branch" ]; then
  exit 0
fi

# If origin has no remote-tracking refs at all, `--not --remotes=origin` below
# excludes nothing, every commit on HEAD counts as unpushed, and we would
# refuse every push in a fresh clone. Fail open.
[ -n "$(git for-each-ref --count=1 refs/remotes/origin 2>/dev/null)" ] || exit 0

# NOTE, and this is the crux of the bug: git runs this hook even when it has
# decided there is nothing to send — it just hands us EMPTY stdin and prints
# "Everything up-to-date". That is not an edge case here, it IS the reported
# failure: `git push origin master` while master is already current, with your
# real commits sitting on some other branch that HEAD points at. So an empty
# push list must NOT be treated as "nothing to check". Verified 2026-08-26:
# the hook fires, stdin is empty, exit 0, and the work stays local.
#
# With $pushed_shas empty the rev-list below degrades exactly right — it asks
# "what is on HEAD that origin does not have", which is the whole question.

# The question: does HEAD carry commits that this push does not deliver and
# that origin does not already have? If so, the push is about to succeed while
# the work you can see in `git log` stays local.
stranded=$(git rev-list --count HEAD --not --remotes=origin $pushed_shas 2>/dev/null)
case "$stranded" in ''|*[!0-9]*) exit 0 ;; esac   # unparseable → fail open
[ "$stranded" -gt 0 ] || exit 0

if [ -n "$pushed_shas" ]; then
  carries="branch(es):${pushed_names# }"
else
  carries="nothing — git reports \"Everything up-to-date\""
fi

cat >&2 <<EOF

  ┌─ REFUSED: branch drift in the workspace root ────────────────────────────

  You are on branch:      $head_branch
  This push carries:      $carries
  Commits on $head_branch that this push does NOT deliver: $stranded

  This push would have printed "[up to date]" and exited 0 while leaving
  those $stranded commit(s) local. git push sends the named BRANCH, not HEAD.

  Confirm for yourself:
      git rev-list --left-right --count origin/master...HEAD
      git log --oneline origin/master..HEAD

  If those commits belong on $head_branch, push the branch you are on:
      git push origin $head_branch

  If they belong on master and landed here by drift (another session moved
  this shared checkout under you), do NOT 'git checkout master' — that yanks
  the tree out from under whatever session is live in it. Use a worktree:
      git worktree add /tmp/ws-master master
      git -C /tmp/ws-master cherry-pick <your shas>
      git -C /tmp/ws-master push origin master
      git branch -f master <new-sha>          # only if master is yours to move
      git worktree remove /tmp/ws-master

  Refused by pre-push ($WS/bin/workspace-branch-drift-pre-push.sh).
  Override with WORKSPACE_ALLOW_DRIFT=1 git push, or --no-verify.

  └──────────────────────────────────────────────────────────────────────────

EOF
exit 1
