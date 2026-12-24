#!/usr/bin/env bash
#
# workspace-commit.sh
# Commit and push workspace changes to GitHub
#
# Usage:
#   workspace-commit.sh "commit message" <path> [<path>...]   # stage only these
#   workspace-commit.sh --all "commit message"                # stage everything
#   workspace-commit.sh --dry-run
#
# WHY PATHS ARE THE DEFAULT. This root is permanently dirty — 60+ paths of
# churning data/*.json, spooled oneshots, other agents' report drops — and
# repos/* holds live checkouts that get staged as GITLINKS the moment a blanket
# add sees them. `git add -A` here cannot produce a scoped commit; it produces a
# commit whose message describes one change and whose diff contains whatever
# else was lying around.
#
# A swept gitlink is the expensive case: it pins a submodule to a commit that may
# exist only on this machine, so the pointer is broken for everyone else. That is
# refused outright below unless you name the path yourself.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../bin/lib/paths.sh"

WORKSPACE_DIR="${OPENCLAW_WORKSPACE:-$KARAKOS_HOME}"
BIG_COMMIT=25

cd "$WORKSPACE_DIR"

usage() {
  cat >&2 <<'EOF'
usage: workspace-commit.sh "commit message" <path> [<path>...]
       workspace-commit.sh --all "commit message"
       workspace-commit.sh --dry-run

Name the paths you changed. --all stages the entire dirty root and is only
correct for a deliberate pre-flow sweep.
EOF
  exit 1
}

# Dry run mode — just show status
if [[ "${1:-}" == "--dry-run" ]]; then
  echo "=== Workspace Status ==="
  echo "Directory: $WORKSPACE_DIR"
  echo ""
  git status --short
  if git diff --quiet && git diff --staged --quiet && [[ -z "$(git ls-files --others --exclude-standard)" ]]; then
    echo "(no changes)"
  fi
  exit 0
fi

STAGE_ALL=0
ALLOW_GITLINKS=0
while [[ "${1:-}" == --* ]]; do
  case "$1" in
    --all)             STAGE_ALL=1; shift ;;
    --allow-gitlinks)  ALLOW_GITLINKS=1; shift ;;
    *) echo "workspace-commit.sh: unknown flag '$1'" >&2; usage ;;
  esac
done

[[ -n "${1:-}" ]] || { echo "Error: commit message required" >&2; usage; }
MESSAGE="$1"; shift

if [[ $STAGE_ALL -eq 0 && $# -eq 0 ]]; then
  echo "Error: no paths given." >&2
  echo "" >&2
  echo "This root has $(git status --porcelain | wc -l | tr -d ' ') dirty paths. Committing all of them under" >&2
  echo "one message is almost never what you want — name what you changed, or pass" >&2
  echo "--all if this is a deliberate sweep." >&2
  exit 1
fi

# Check for changes
if git diff --quiet && git diff --staged --quiet && [[ -z "$(git ls-files --others --exclude-standard)" ]]; then
  echo "No changes to commit."
  exit 0
fi

if [[ $STAGE_ALL -eq 1 ]]; then
  git add -A
else
  git add -- "$@"
fi

# Nothing matched — a typo'd path should not produce an empty commit.
if git diff --cached --quiet; then
  echo "Nothing staged. Did the paths match anything?" >&2
  exit 1
fi

# Mode 160000 in the staged tree is a gitlink — a submodule pointer. Sweeping one
# in commits a SHA that may only exist locally.
GITLINKS="$(git diff --cached --raw | awk '$2 == "160000" || $1 ~ /160000/ {print $NF}')"
if [[ -n "$GITLINKS" && $ALLOW_GITLINKS -eq 0 ]]; then
  echo "Refusing: this would commit gitlink(s):" >&2
  echo "$GITLINKS" | sed 's/^/  /' >&2
  echo "" >&2
  echo "A gitlink pins a submodule to a specific commit. If that commit only exists" >&2
  echo "on this machine, the pointer is broken for every other checkout." >&2
  echo "Unstage them, or pass --allow-gitlinks if you mean it." >&2
  git reset -q
  exit 1
fi

STAGED_COUNT="$(git diff --cached --name-only | wc -l | tr -d ' ')"
if [[ $STAGED_COUNT -gt $BIG_COMMIT ]]; then
  echo "Note: staging $STAGED_COUNT files under one message." >&2
fi

# Show what's actually going in — the staged set, not the working tree.
echo "=== Staged ($STAGED_COUNT files) ==="
git diff --cached --name-status
echo ""

# Say which branch this is landing on, every time. This root is a SHARED
# checkout: on 2026-08-26 a concurrent session checked out a feature branch in
# it mid-session, and two commits landed there instead of on master with
# nothing in the output to suggest it. The branch is not noise here.
BRANCH="$(git symbolic-ref --quiet --short HEAD 2>/dev/null || echo '(detached)')"
echo "=== Committing to branch: $BRANCH ==="
if [[ "$BRANCH" != "master" ]]; then
  echo "  NOTE: this root's working branch is master. If you did not deliberately" >&2
  echo "  switch to '$BRANCH', another session moved this shared checkout under you." >&2
fi
echo ""

git commit -m "$MESSAGE"

# Push. This root sits permanently dirty (see the header) and is churned by
# background daemons, so a push landing between our fetch and our push is
# routine, not exceptional -- two sessions hit exactly this six hours apart
# on 2026-08-14 and hand-rolled rebase/stash/checkout for 70s each without
# getting anywhere cleaner. --autostash is the correct tool for "rebase with
# a dirty tree": it stashes, rebases onto the fetched remote, and restores,
# without us choosing what to stash. One retry, not a loop -- if it fails
# twice this needs a human, not a third guess.
echo ""
echo "Pushing to origin..."
if ! git push 2>/tmp/workspace-commit-push-err.$$; then
  cat /tmp/workspace-commit-push-err.$$ >&2
  if grep -q "rejected" /tmp/workspace-commit-push-err.$$; then
    echo "" >&2
    echo "Push rejected (remote moved). Retrying: pull --rebase --autostash, then push." >&2
    rm -f /tmp/workspace-commit-push-err.$$
    if git pull --rebase --autostash && git push; then
      RETRY_UNPUSHED="$(git rev-list --count HEAD --not --remotes=origin 2>/dev/null || echo '')"
      if [[ "$RETRY_UNPUSHED" =~ ^[0-9]+$ && "$RETRY_UNPUSHED" -gt 0 ]]; then
        echo "" >&2
        echo "Rebase retry pushed but $RETRY_UNPUSHED commit(s) are still not on origin." >&2
        echo "This needs a human -- see 'git log --oneline HEAD --not --remotes=origin'." >&2
        exit 1
      fi
      echo ""
      echo "Done (after one rebase retry). Verified on origin."
      exit 0
    fi
    echo "" >&2
    echo "Retry failed too -- this needs a human, not another automated guess." >&2
    exit 1
  fi
  rm -f /tmp/workspace-commit-push-err.$$
  exit 1
fi
rm -f /tmp/workspace-commit-push-err.$$

# Do NOT trust push's exit code as proof the commit shipped. `git push` sends
# the named BRANCH, not HEAD -- so if HEAD has drifted onto another branch,
# `git push origin master` prints "= [up to date] master -> master" and exits
# 0 while your commits stay local. That is exactly what happened here on
# 2026-08-26 10:10, and every ordinary check looked clean: `git log` follows
# HEAD and showed the commits sitting right there, apparently pushed.
#
# rev-list against the remote-tracking refs is the check that actually asks
# "did this reach origin". Same lesson as the silent rg kill and the confident
# build report with no PR: exit 0 plus plausible output is not evidence.
UNPUSHED="$(git rev-list --count HEAD --not --remotes=origin 2>/dev/null || echo '')"
if [[ "$UNPUSHED" =~ ^[0-9]+$ && "$UNPUSHED" -gt 0 ]]; then
  echo "" >&2
  echo "PUSH REPORTED SUCCESS BUT DID NOT DELIVER YOUR COMMITS." >&2
  echo "" >&2
  echo "  $UNPUSHED commit(s) on HEAD ($BRANCH) are not on origin:" >&2
  git log --oneline HEAD --not --remotes=origin 2>/dev/null | sed 's/^/    /' >&2
  echo "" >&2
  echo "  git push sends the named branch, not HEAD. If this root drifted onto" >&2
  echo "  '$BRANCH', push it explicitly:  git push origin $BRANCH" >&2
  echo "" >&2
  echo "  If these belong on master, recover WITHOUT 'git checkout master'" >&2
  echo "  (that yanks the tree from under any live session) -- use a worktree:" >&2
  echo "    git worktree add /tmp/ws-master master" >&2
  echo "    git -C /tmp/ws-master cherry-pick <shas>" >&2
  echo "    git -C /tmp/ws-master push origin master" >&2
  echo "    git worktree remove /tmp/ws-master" >&2
  exit 1
fi

echo ""
echo "Verified: HEAD ($BRANCH) is on origin."
echo "Done."
