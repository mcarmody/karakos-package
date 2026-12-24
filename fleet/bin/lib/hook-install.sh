#!/bin/bash
# bin/lib/hook-install.sh — git-hook installer bodies, sourced by
# bin/install-git-hooks.sh (and the two legacy shims).  ANDURIL 4.1.4.
#
# Each function takes the old installer's argument (none = install/refresh,
# --check, --selftest) and runs as a SUBSHELL, so the original `exit` calls and
# the selftest's EXIT trap behave exactly as they did as standalone scripts and
# cannot leak into the caller.  Bodies are moved unchanged from:
#   hook_install_workspace_guard  <- bin/install-workspace-hooks.sh
#   hook_install_repo_claim       <- bin/install-repo-claim-hooks.sh
# (workspace-root branch-drift pre-push guard; one-agent-per-tree pre-commit
# claim guard in every repos/* checkout).

. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/paths.sh"
hook_install_workspace_guard() (
  set -uo pipefail
  set -- "$@"
  WS="${OPENCLAW_WORKSPACE:-$KARAKOS_HOME}"
  HOOK_SRC="$WS/bin/workspace-branch-drift-pre-push.sh"

    # ---------------------------------------------------------------- selftest ---
    # The guard exists to say no. A guard that silently says yes is worse than
    # none, because the board will read as protected. Prove the refusal against a
    # real push into a real remote before trusting the install.
    if [ "${1:-}" = "--selftest" ]; then
      tmp=$(mktemp -d) || exit 1
      trap 'rm -rf "$tmp"' EXIT
      fail=0

      git init -q --bare "$tmp/origin.git"
      fakews="$tmp/home/.karakos/workspace"
      mkdir -p "$(dirname "$fakews")"
      git clone -q "$tmp/origin.git" "$fakews" 2>/dev/null
      (
        cd "$fakews" || exit 1
        git config user.email t@t && git config user.name t
        git symbolic-ref HEAD refs/heads/master
      ) >/dev/null 2>&1
      mkdir -p "$fakews/.git/hooks"
      ln -sf "$HOOK_SRC" "$fakews/.git/hooks/pre-push"

      run() { ( cd "$fakews" && OPENCLAW_WORKSPACE="$fakews" "$@" ) >/dev/null 2>&1; }

      # 1. Baseline: on master, pushing master. Must be allowed.
      echo a > "$fakews/a"; run git add a; run git commit -q -m first
      if run git push -q origin master; then
        echo "  ok    on master, pushing master — allowed"
      else
        echo "  BROKEN a normal same-branch push was refused" >&2; fail=1
      fi

      # 1b. The most common push in the world: on master, already up to date, so
      # git hands the hook EMPTY stdin. Must NOT be refused — this is where a
      # careless fix for case 2 turns into a root that cannot push at all.
      if run git push -q origin master; then
        echo "  ok    on master, nothing to push — allowed (no false positive)"
      else
        echo "  BROKEN a no-op up-to-date push was refused" >&2; fail=1
      fi

      # 2. The actual bug: drifted onto another branch, pushing master. Must refuse.
      run git checkout -q -b fix/drift
      echo b > "$fakews/b"; run git add b; run git commit -q -m drifted
      echo c > "$fakews/c"; run git add c; run git commit -q -m drifted2
      if run git push -q origin master; then
        echo "  BROKEN drifted onto fix/drift, pushed master, and it was ALLOWED" >&2
        fail=1
      else
        echo "  ok    drifted onto fix/drift, pushing master — refused"
      fi

      # 3. Pushing the branch you are actually on is the fix. Must be allowed.
      if run git push -q origin fix/drift; then
        echo "  ok    pushing the branch you are on — allowed"
      else
        echo "  BROKEN pushing your own branch was refused" >&2; fail=1
      fi

      # 4. The escape hatch must work, or a false positive becomes a wedged root.
      if ( cd "$fakews" && OPENCLAW_WORKSPACE="$fakews" \
           WORKSPACE_ALLOW_DRIFT=1 git push -q origin master ) >/dev/null 2>&1; then
        echo "  ok    WORKSPACE_ALLOW_DRIFT=1 overrides"
      else
        echo "  BROKEN the escape hatch did not override" >&2; fail=1
      fi

      # 5. A checkout that is not the workspace root must be ignored entirely.
      git init -q --bare "$tmp/other-origin.git"
      git clone -q "$tmp/other-origin.git" "$tmp/other" 2>/dev/null
      (
        cd "$tmp/other" && git config user.email t@t && git config user.name t
        git symbolic-ref HEAD refs/heads/master
      ) >/dev/null 2>&1
      mkdir -p "$tmp/other/.git/hooks"
      ln -sf "$HOOK_SRC" "$tmp/other/.git/hooks/pre-push"
      echo x > "$tmp/other/f"
      ( cd "$tmp/other" && git add f && git commit -q -m t \
          && git push -q origin master && git checkout -q -b elsewhere \
          && echo y > g && git add g && git commit -q -m t2 \
          && OPENCLAW_WORKSPACE="$fakews" git push -q origin master ) >/dev/null 2>&1
      if [ $? -eq 0 ]; then
        echo "  ok    a checkout outside the workspace root is not guarded"
      else
        echo "  BROKEN a checkout outside the workspace root was refused" >&2; fail=1
      fi

      [ "$fail" -eq 0 ] && echo "selftest: PASS" || echo "selftest: FAIL" >&2
      exit "$fail"
    fi

    # ----------------------------------------------------------------- install ---
    check_only=0
    [ "${1:-}" = "--check" ] && check_only=1

    [ -x "$HOOK_SRC" ] || { echo "missing or not executable: $HOOK_SRC" >&2; exit 1; }

    cd "$WS" 2>/dev/null || { echo "no workspace at $WS" >&2; exit 1; }
    cd_=$(git rev-parse --git-dir 2>/dev/null) || { echo "$WS is not a git checkout" >&2; exit 1; }
    hook="$cd_/hooks/pre-push"

    if [ -e "$hook" ] || [ -L "$hook" ]; then
      if [ "$(readlink -f "$hook" 2>/dev/null)" = "$(readlink -f "$HOOK_SRC")" ]; then
        echo "pre-push drift guard: already current"
        exit 0
      fi
      echo "pre-push drift guard: SKIP — $hook exists and is not ours, not overwriting" >&2
      exit 1
    fi

    if [ "$check_only" -eq 1 ]; then
      echo "pre-push drift guard: NOT installed (would install $hook)"
      exit 1
    fi

    mkdir -p "$cd_/hooks"
    ln -sf "$HOOK_SRC" "$hook"
    echo "pre-push drift guard: installed at $hook"

)

hook_install_repo_claim() (
  set -uo pipefail
  WS="$KARAKOS_HOME"
  HOOK_SRC="$WS/bin/repo-claim-pre-commit.sh"
  REPOS="$WS/repos"

    # ---------------------------------------------------------------- selftest ---
    # The guard exists to say no. A guard that silently says yes is worse than none,
    # because the board will read as protected. So prove the refusal in a throwaway
    # repo before trusting the install.
    if [ "${1:-}" = "--selftest" ]; then
      tmp=$(mktemp -d) || exit 1
      trap 'rm -rf "$tmp"' EXIT
      fail=0

      # A tree OUTSIDE repos/ must be ignored entirely, even while claimed.
      git -C "$tmp" init -q outside
      ( cd "$tmp/outside" \
          && git config user.email t@t && git config user.name t \
          && mkdir -p .git/hooks && ln -sf "$HOOK_SRC" .git/hooks/pre-commit \
          && echo x > f && git add f && git commit -q -m t ) >/dev/null 2>&1
      if [ $? -eq 0 ]; then
        echo "  ok    a checkout outside repos/ is not guarded"
      else
        echo "  BROKEN a checkout outside repos/ was refused" >&2; fail=1
      fi

      # A BUSY claim must refuse the commit. Simulate by pointing the hook at a
      # stub repo-claim.sh that always reports BUSY, via a redirected HOME.
      mkdir -p "$tmp/fakehome/.karakos/workspace/bin" "$tmp/fakehome/.karakos/workspace/repos"
      printf '#!/bin/sh\necho "BUSY  stub — held by pid 4242"\nexit 1\n' \
        > "$tmp/fakehome/.karakos/workspace/bin/repo-claim.sh"
      chmod +x "$tmp/fakehome/.karakos/workspace/bin/repo-claim.sh"
      cp "$HOOK_SRC" "$tmp/fakehome/.karakos/workspace/bin/repo-claim-pre-commit.sh"

      guarded="$tmp/fakehome/.karakos/workspace/repos/demo"
      git init -q "$guarded"
      ( cd "$guarded" && git config user.email t@t && git config user.name t )
      mkdir -p "$guarded/.git/hooks"
      ln -sf "$tmp/fakehome/.karakos/workspace/bin/repo-claim-pre-commit.sh" \
        "$guarded/.git/hooks/pre-commit"

      echo x > "$guarded/f"
      ( cd "$guarded" && HOME="$tmp/fakehome" git add f \
          && HOME="$tmp/fakehome" git commit -q -m t ) >/dev/null 2>&1
      if [ $? -ne 0 ]; then
        echo "  ok    a BUSY claim refuses the commit"
      else
        echo "  BROKEN a BUSY claim did NOT refuse the commit" >&2; fail=1
      fi

      # NO_CLAIM=1 must still get through, or there is no escape hatch.
      ( cd "$guarded" && HOME="$tmp/fakehome" NO_CLAIM=1 git commit -q -m t ) \
        >/dev/null 2>&1
      if [ $? -eq 0 ]; then
        echo "  ok    NO_CLAIM=1 overrides the refusal"
      else
        echo "  BROKEN NO_CLAIM=1 did not override" >&2; fail=1
      fi

      # A linked worktree must be exempt, or every build worktree inherits this
      # hook and gets refused by the session that dispatched it.
      ( cd "$guarded" && HOME="$tmp/fakehome" NO_CLAIM=1 git worktree add -q \
          "$tmp/wt" -b wtbranch ) >/dev/null 2>&1
      echo y > "$tmp/wt/g"
      ( cd "$tmp/wt" && HOME="$tmp/fakehome" git add g \
          && HOME="$tmp/fakehome" git commit -q -m t ) >/dev/null 2>&1
      if [ $? -eq 0 ]; then
        echo "  ok    a linked worktree is exempt (build pipeline survives)"
      else
        echo "  BROKEN a linked worktree was refused — this breaks every build" >&2; fail=1
      fi

      [ "$fail" -eq 0 ] && echo "selftest: PASS" || echo "selftest: FAIL" >&2
      exit "$fail"
    fi

    # ----------------------------------------------------------------- install ---
    [ -x "$HOOK_SRC" ] || { echo "not executable: $HOOK_SRC" >&2; exit 2; }
    [ -d "$REPOS" ]    || { echo "no such dir: $REPOS" >&2; exit 2; }

    check_only=0
    [ "${1:-}" = "--check" ] && check_only=1

    installed=0; already=0; skipped_wt=0; foreign=0

    for d in "$REPOS"/*/; do
      repo=$(basename "$d")
      [ -e "$d/.git" ] || continue

      # Skip linked worktrees: they share the parent's hooks dir, so installing
      # "into" one would write the parent's hook a second time and the exemption
      # in the hook itself already covers them at runtime.
      gd=$(git -C "$d" rev-parse --absolute-git-dir 2>/dev/null) || continue
      cd_=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || continue
      if [ "$gd" != "$cd_" ]; then
        skipped_wt=$((skipped_wt + 1))
        continue
      fi

      hook="$cd_/hooks/pre-commit"

      if [ -L "$hook" ] && [ "$(readlink -f "$hook")" = "$(readlink -f "$HOOK_SRC")" ]; then
        already=$((already + 1))
        continue
      fi

      if [ -e "$hook" ]; then
        echo "  SKIP  $repo — has its own pre-commit hook, not overwriting"
        foreign=$((foreign + 1))
        continue
      fi

      if [ "$check_only" -eq 1 ]; then
        echo "  would install: $repo"
        installed=$((installed + 1))
        continue
      fi

      mkdir -p "$cd_/hooks"
      ln -sf "$HOOK_SRC" "$hook"
      echo "  installed: $repo"
      installed=$((installed + 1))
    done

    echo "pre-commit claim guard: $installed installed, $already already current, $foreign foreign hooks left alone, $skipped_wt linked worktrees skipped"

)
