#!/usr/bin/env bash
#
# vault-sync.sh
# Git sync operations for the Obsidian vault
#
# Usage:
#   vault-sync.sh pull              Pull latest changes
#   vault-sync.sh push "message"    Stage all, commit, push
#   vault-sync.sh status            Show what has changed

set -euo pipefail

VAULT_DIR="$HOME/.karakos/vault"

cd "$VAULT_DIR"

case "${1:-}" in
  pull)
    echo "=== Pulling vault changes ==="
    # --autostash: the vault routinely carries uncommitted note edits, so a
    # plain --rebase aborts on a dirty tree (same fix as the workspace sync).
    git pull --rebase --autostash 2>&1
    echo "Done."
    ;;

  push)
    if [[ -z "${2:-}" ]]; then
      echo "Error: commit message required"
      echo "Usage: vault-sync.sh push \"your commit message\""
      exit 1
    fi

    MESSAGE="$2"

    if git diff --quiet && git diff --staged --quiet && [[ -z "$(git ls-files --others --exclude-standard)" ]]; then
      echo "No changes to commit."
      exit 0
    fi

    echo "=== Changes ==="
    git status --short
    echo ""

    git add -A
    git commit -m "$MESSAGE"

    echo ""
    echo "Pushing to origin..."
    git push

    echo ""
    echo "Done."
    ;;

  status)
    echo "=== Vault Status ==="
    echo "Directory: $VAULT_DIR"
    echo ""
    git status --short
    if git diff --quiet && git diff --staged --quiet && [[ -z "$(git ls-files --others --exclude-standard)" ]]; then
      echo "(no changes)"
    fi
    ;;

  *)
    echo "Usage: vault-sync.sh {pull|push|status}"
    echo ""
    echo "  pull              Pull latest changes from GitHub"
    echo "  push \"message\"    Stage all, commit with message, push"
    echo "  status            Show uncommitted changes"
    exit 1
    ;;
esac
