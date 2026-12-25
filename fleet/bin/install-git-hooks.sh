#!/bin/bash
# Install the workspace repo's git hooks:
#   pre-commit  -> bin/hooks/pre-commit-secrets.py  (secret/forbidden-path guard)
#   commit-msg  -> the council protected-path gate is retired (turned off 2026-11-02,
#                  deleted 2026-12-13); this script removes its stale link where found.
#
# Symlinks rather than copies (same as install-workspace-hooks.sh for the
# pre-push guard), so editing bin/hooks/pre-commit-secrets.py takes effect
# immediately and the hook cannot drift onto a stale copy.
#
# Idempotent: re-running on an installed hook is a no-op that says so.
# Refuses to clobber a pre-existing pre-commit hook that is not ours.
# Git worktrees share the main checkout's .git/hooks, so one install covers
# every worktree under .claude/worktrees/ too.
#
# Run daily by cron on every host that commits (config/crontab.known-good),
# because a hook installed by hand once goes missing: a new clone on another
# host never got the guard. Nothing errored
# and nothing checked, so commits from that clone were
# unguarded for days. The hook lives in .git/hooks, which is per-clone
# and never travels with the repo — so any new clone, on any host, starts
# without it. A daily idempotent re-install is the only thing that survives
# the next host move.
#
# Still fine to run by hand at any time:
#
#   bin/install-git-hooks.sh            # install / refresh (--scope workspace)
#   bin/install-git-hooks.sh --check    # report only, change nothing (exit 1 if missing)
#   bin/install-git-hooks.sh --selftest # prove the guard refuses a token and a secrets/ path
#   bin/install-git-hooks.sh --uninstall   # (workspace scope: pre-commit + commit-msg only)
#
# --scope workspace|repos|all (default workspace; repos is opt-in, so the daily cron never plants hooks in shared clones), ANDURIL 4.1.4:
#   workspace  pre-commit secret guard (above) AND the
#              pre-push branch-drift guard (was install-workspace-hooks.sh)
#   repos      the one-agent-per-tree pre-commit claim guard in every repos/*
#              checkout (was install-repo-claim-hooks.sh)
# The last two bodies live in bin/lib/hook-install.sh; the old script names are
# one-line shims onto it.

set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WS="${OPENCLAW_WORKSPACE:-$KARAKOS_HOME}"
HOOK_SRC="$WS/bin/hooks/pre-commit-secrets.py"
# Follow links to this script (a git hook, ~/.local/bin) one at a time, stopping before one that
# leads into the engine (a tree holding EXPORT.json): the household's neighbours are not there.
self=$0
while [ -L "$self" ]; do
  to=$(readlink "$self")
  case $to in /*) ;; *) to=$(dirname "$self")/$to ;; esac
  at=$(CDPATH= cd -P "$(dirname "$to")" && pwd) || break
  while [ "$at" != / ] && [ ! -e "$at/EXPORT.json" ]; do at=$(dirname "$at"); done
  [ "$at" = / ] || break
  self=$to
done
# shellcheck source=lib/hook-install.sh
. "$(CDPATH= cd -P "$(dirname "$self")" && pwd)/lib/hook-install.sh"

check_only=0; uninstall=0; selftest=0; SCOPE=workspace
while [ $# -gt 0 ]; do
  case "$1" in
    --check) check_only=1 ;;
    --uninstall) uninstall=1 ;;
    --selftest) selftest=1 ;;
    --scope) SCOPE="${2:-}"; shift ;;
    -h|--help) sed -n '2,/^set -uo/p' "$0" | sed 's/^# \{0,1\}//' | sed '$d'; exit 0 ;;
    *) echo "usage: $0 [--scope workspace|repos|all] [--check|--selftest|--uninstall]" >&2; exit 2 ;;
  esac
  shift
done
case "$SCOPE" in workspace|repos|all) ;; *) echo "bad --scope '$SCOPE' (workspace|repos|all)" >&2; exit 2 ;; esac

# ---------------------------------------------------------------- selftest ---
# A guard that silently says yes is worse than none. Prove the refusal in a
# throwaway repo before trusting the install. Uses the fallback scanner path
# when gitleaks is absent and the gitleaks path when it is present — whichever
# the real hook would use on this host.
commit_hooks_selftest() (
  tmp=$(mktemp -d) || exit 1
  trap 'rm -rf "$tmp"' EXIT
  fail=0
  repo="$tmp/repo"
  git init -q "$repo"
  cp "$WS/.gitleaks.toml" "$repo/.gitleaks.toml" 2>/dev/null
  # the hook takes lib/paths.py from the checkout it guards, and refuses without it
  mkdir -p "$repo/lib" && cp "$WS/lib/paths.py" "$repo/lib/paths.py" || exit 1
  (
    cd "$repo" && git config user.email t@t && git config user.name t \
      && mkdir -p .git/hooks && ln -sf "$HOOK_SRC" .git/hooks/pre-commit
  ) >/dev/null 2>&1
  run() { ( cd "$repo" && "$@" ) >/dev/null 2>&1; }

  # 1. Baseline: an ordinary file commits.
  echo "hello" > "$repo/README.md"; run git add README.md
  if run git commit -q -m baseline; then
    echo "  ok    ordinary file — allowed"
  else
    echo "  BROKEN an ordinary commit was refused" >&2; fail=1
  fi

  # 2. A GitHub-token-shaped string must be refused.
  printf 'GITHUB_TOKEN=ghp_%s\n' "$(head -c 4000 /dev/urandom | tr -dc 'A-Za-z0-9' | head -c 36)" > "$repo/leak.sh"
  run git add leak.sh
  if run git commit -q -m leak; then
    echo "  BROKEN a ghp_ token was ALLOWED" >&2; fail=1
  else
    echo "  ok    ghp_ token — refused"
  fi
  run git rm -q --cached leak.sh; rm -f "$repo/leak.sh"

  # 3. A file under secrets/ must be refused by path, whatever it contains.
  mkdir -p "$repo/secrets"; echo "nothing to see" > "$repo/secrets/note.txt"
  run git add secrets/note.txt
  if run git commit -q -m secrets; then
    echo "  BROKEN a secrets/ path was ALLOWED" >&2; fail=1
  else
    echo "  ok    secrets/ path — refused"
  fi
  run git rm -q --cached secrets/note.txt; rm -rf "$repo/secrets"

  # 4. The documented placeholder shape must NOT be refused.
  printf 'curl -H "Authorization: Bearer $TOKEN" https://example.invalid\n' > "$repo/ok.sh"
  run git add ok.sh
  if run git commit -q -m placeholder; then
    echo "  ok    Authorization: Bearer \$TOKEN — allowed (no false positive)"
  else
    echo "  BROKEN the \$TOKEN placeholder shape was refused" >&2; fail=1
  fi

  # 5. .env.example is documentation and must be allowed; .env must not.
  echo "GITHUB_PERSONAL_ACCESS_TOKEN=" > "$repo/.env.example"; run git add .env.example
  if run git commit -q -m envexample; then
    echo "  ok    .env.example — allowed"
  else
    echo "  BROKEN .env.example was refused" >&2; fail=1
  fi
  echo "X=1" > "$repo/.env"; run git add -f .env
  if run git commit -q -m env; then
    echo "  BROKEN .env was ALLOWED" >&2; fail=1
  else
    echo "  ok    .env — refused"
  fi

  [ "$fail" -eq 0 ] && echo "selftest: PASS" || echo "selftest: FAIL" >&2
  exit "$fail"
)

# ----------------------------------------------------------------- install ---
commit_hooks_install() (
for src in "$HOOK_SRC"; do
  [ -x "$src" ] || { echo "missing or not executable: $src" >&2; exit 1; }
done

cd "$WS" 2>/dev/null || { echo "no workspace at $WS" >&2; exit 1; }
# --git-common-dir, not --git-dir: from a worktree the hooks live in the main
# checkout's .git, and that is where git looks for them.
gd=$(git rev-parse --git-common-dir 2>/dev/null) || { echo "$WS is not a git checkout" >&2; exit 1; }
case "$gd" in /*) ;; *) gd="$WS/$gd" ;; esac

# install_one <hook name> <source> <label>. Returns 0 installed/current/removed,
# 1 missing (--check) or blocked by a foreign hook.
install_one() {
  local name="$1" src="$2" label="$3" hook="$gd/hooks/$1" ours=0
  if [ -e "$hook" ] || [ -L "$hook" ]; then
    [ "$(readlink -f "$hook" 2>/dev/null)" = "$(readlink -f "$src")" ] && ours=1
  fi
  if [ "$uninstall" -eq 1 ]; then
    if [ "$ours" -eq 1 ]; then rm -f "$hook"; echo "$label: removed $hook"; return 0; fi
    echo "$label: not installed (nothing removed)"; return 0
  fi
  if [ "$ours" -eq 1 ]; then
    echo "$label: already current"
    return 0
  fi
  if [ -e "$hook" ] || [ -L "$hook" ]; then
    echo "$label: SKIP — $hook exists and is not ours, not overwriting" >&2
    return 1
  fi
  if [ "$check_only" -eq 1 ]; then
    echo "$label: NOT installed (would install $hook)"
    return 1
  fi
  mkdir -p "$gd/hooks"
  ln -sf "$src" "$hook"
  echo "$label: installed at $hook"
  if [ "$name" = pre-commit ] && ! command -v gitleaks >/dev/null 2>&1; then
    echo "note: gitleaks is not installed; the hook is using its built-in fallback scanner." \
         "For the full ruleset: sudo apt install gitleaks"
  fi
}

rc=0
install_one pre-commit "$HOOK_SRC" "pre-commit secret guard" || rc=1
# The council gate is retired (off 2026-11-02, deleted 2026-12-13). This removes its commit-msg
# link wherever it is still installed (the link now dangles).
cm="$gd/hooks/commit-msg"
if [ -L "$cm" ] && [ "$(basename "$(readlink "$cm" 2>/dev/null)")" = "council-gate.py" ]; then
  if [ "$check_only" -eq 1 ]; then echo "commit-msg council gate: stale link installed, would remove"
  else rm -f "$cm"; echo "commit-msg council gate: removed stale link $cm"; fi
fi
exit "$rc"
)

# ---------------------------------------------------------------- dispatch ---
rc=0
if [ "$selftest" -eq 1 ]; then
  [ "$SCOPE" != repos ]     && { commit_hooks_selftest || rc=1; hook_install_workspace_guard --selftest || rc=1; }
  [ "$SCOPE" != workspace ] && { hook_install_repo_claim --selftest || rc=1; }
  exit "$rc"
fi
if [ "$SCOPE" != repos ]; then
  commit_hooks_install || rc=1
  if [ "$uninstall" -eq 0 ]; then
    if [ "$check_only" -eq 1 ]; then hook_install_workspace_guard --check || rc=1
    else hook_install_workspace_guard || rc=1; fi
  fi
fi
if [ "$SCOPE" != workspace ] && [ "$uninstall" -eq 0 ]; then
  if [ "$check_only" -eq 1 ]; then hook_install_repo_claim --check || rc=1
  else hook_install_repo_claim || rc=1; fi
fi
exit "$rc"
