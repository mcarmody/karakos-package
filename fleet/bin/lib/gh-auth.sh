#!/usr/bin/env bash
# gh-auth.sh — ephemeral GitHub credential injection for bash scripts.
#
# Why: plaintext-at-rest storage of a GitHub token in ~/.git-credentials or in
# gh's own config is a serious risk. A keyring daemon does not fix it on a
# headless host, because keyring helpers just relocate the plaintext problem
# behind an auto-unlocked daemon. The fix is: nothing lives on disk as a
# git-managed credential store; every call reads the token file FRESH and
# injects it for that one subprocess only.
#
# Usage:
#   source "$WS/bin/lib/gh-auth.sh"
#   git_authed fetch origin
#   git_authed push origin main
#   gh_authed pr list --repo owner/repo --json number
#
# Local-only git operations (status, log, diff, commit, branch) don't talk to
# a remote and don't need this — keep using plain `git` for those.
#
# Token never appears in argv (so it can't leak via a bystander `ps aux` the
# way vercel-api.sh's own comment warns against for its curl token) — it's
# passed via GIT_CONFIG_KEY_N/GIT_CONFIG_VALUE_N env vars to the git child
# process, which is the documented ephemeral-config mechanism doing the same
# job as `-c http.extraHeader=...` (git-config(1)) without putting the header
# value on the command line.
#
# Since 2026-11-08 the token is a 1-hour GitHub App installation token for the
# repo's owner, minted/cached by bin/gh-app-token, when the App is installed on
# that owner (the configured GitHub App owners). Anything else — uninstalled
# owners, owner-less calls such as
# `gh api user` / `gh search`, a failed mint, the kill switch — falls back to
# the PAT exactly as before. See docs/github-credentials.md.

GH_AUTH_SECRET_FILE="${GH_AUTH_SECRET_FILE:-$HOME/.karakos/secrets/github-pat}"

# shellcheck disable=SC1090
_GH_AUTH_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$_GH_AUTH_LIB_DIR/log-sanitize.sh"

# _gh_auth_token [owner] — print the token to use. With an owner, try the App
# installation token first (bin/gh-app-token; any non-zero exit or empty output
# means "not installed / disabled / error"); otherwise read the PAT fresh.
_gh_auth_token() {
  local owner="${1:-}" app_token=""
  if [ -n "$owner" ] && [ -x "$_GH_AUTH_LIB_DIR/../gh-app-token" ]; then
    if app_token="$("$_GH_AUTH_LIB_DIR/../gh-app-token" "$owner" 2>/dev/null)" && [ -n "$app_token" ]; then
      printf '%s' "$app_token" | tr -d '[:space:]'
      return 0
    fi
  fi
  if [ ! -r "$GH_AUTH_SECRET_FILE" ]; then
    echo "gh-auth: secret file not readable: $GH_AUTH_SECRET_FILE" >&2
    return 1
  fi
  # Trim whitespace/newlines — the header value must be exact.
  tr -d '[:space:]' < "$GH_AUTH_SECRET_FILE"
}

# _gh_auth_owner_from_url <url> — echo the GitHub owner from
# https://github.com/<owner>/..., git@github.com:<owner>/... or
# ssh://git@github.com/<owner>/...; empty for anything else.
_gh_auth_owner_from_url() {
  local u="${1:-}" rest=""
  case "$u" in
    https://github.com/*|http://github.com/*) rest="${u#*://github.com/}" ;;
    https://*@github.com/*) rest="${u#*@github.com/}" ;;
    git@github.com:*) rest="${u#git@github.com:}" ;;
    ssh://git@github.com/*) rest="${u#ssh://git@github.com/}" ;;
    *) return 0 ;;
  esac
  rest="${rest%%/*}"
  case "$rest" in
    ""|*[!A-Za-z0-9-]*) return 0 ;;
  esac
  printf '%s\n' "$rest"
}

# _gh_auth_owner_from_remote <remote-name-or-url> [dir] — owner for a URL, or
# for a named remote looked up in the repo at dir (default: cwd). Empty on any
# failure, which means "use the PAT".
_gh_auth_owner_from_remote() {
  local r="${1:-}" dir="${2:-}" url=""
  case "$r" in
    *://*|*@*:*) _gh_auth_owner_from_url "$r"; return 0 ;;
  esac
  if [ -n "$dir" ]; then
    url="$(git -C "$dir" remote get-url "$r" 2>/dev/null)" || return 0
  else
    url="$(git remote get-url "$r" 2>/dev/null)" || return 0
  fi
  _gh_auth_owner_from_url "$url"
}

# _gh_auth_git_owner <git-args...> — infer the owner a git command talks to.
# clone: first URL-looking arg. fetch|pull|push|ls-remote|remote: the next
# non-option arg (remote name or URL), else origin. Anything else: empty.
_gh_auth_git_owner() {
  local dir="" sub="" arg="" skip=0 prev="" target=""
  for arg in "$@"; do
    if [ "$skip" = 1 ]; then
      skip=0
      [ "$prev" = "-C" ] && dir="$arg"
      continue
    fi
    if [ -z "$sub" ]; then
      case "$arg" in
        -C|-c|--git-dir|--work-tree|--namespace|--exec-path) skip=1; prev="$arg"; continue ;;
        -*) continue ;;
      esac
      sub="$arg"
      case "$sub" in
        clone|fetch|pull|push|ls-remote|remote) ;;
        *) return 0 ;;
      esac
      continue
    fi
    if [ "$sub" = clone ]; then
      case "$arg" in
        *://*|git@*:*) _gh_auth_owner_from_url "$arg"; return 0 ;;
      esac
      continue
    fi
    case "$arg" in
      --depth|--deepen|--shallow-since|--shallow-exclude|-j|--jobs|-o|--push-option|--upload-pack|--receive-pack|--exec|--server-option|--sort)
        skip=1; prev="$arg"; continue ;;
      -*) continue ;;
    esac
    if [ "$sub" = remote ]; then
      case "$arg" in
        add|remove|rm|rename|set-url|get-url|show|update|prune|set-head|set-branches) continue ;;
      esac
    fi
    target="$arg"
    break
  done
  [ -n "$sub" ] || return 0
  [ "$sub" != clone ] || return 0
  [ -n "$target" ] || target="origin"
  _gh_auth_owner_from_remote "$target" "$dir"
}

# git_authed <git-args...> — run git against a remote with an ephemeral
# Authorization header, read fresh from disk for this call only. Never
# writes the token to any git config file, credential store, or argv.
#
# Set GIT_AUTHED_TIMEOUT=<seconds> to bound the call. This is a shell
# FUNCTION, so `timeout 30 git_authed ...` cannot work — timeout(1) execs a
# binary and never sees a function, and the call dies with "command not
# found". Anywhere that used to write `timeout N git fetch` and needs auth
# now, set the env var instead.
git_authed() {
  local token owner
  owner="$(_gh_auth_git_owner "$@" || true)"
  token="$(_gh_auth_token "$owner")" || return 1
  register_secret "$token"
  local basic
  basic="$(printf '%s' "x-access-token:${token}" | base64 | tr -d '\n')"   # not -w0: macOS base64 has no -w, prints its usage instead (Mac leg, 2026-09-03)
  local -a runner=()
  if [ -n "${GIT_AUTHED_TIMEOUT:-}" ]; then
    runner=(timeout "$GIT_AUTHED_TIMEOUT")
  fi
  GIT_CONFIG_COUNT=1 \
  GIT_CONFIG_KEY_0="http.extraHeader" \
  GIT_CONFIG_VALUE_0="AUTHORIZATION: basic ${basic}" \
    ${runner[@]+"${runner[@]}"} git "$@"   # not plain "${runner[@]}": empty array + set -u is "unbound variable" on bash < 4.4 (Mac leg is 3.2)
}

# _gh_auth_gh_owner <gh-args...> — infer the owner a gh command targets, first
# match wins: --repo X/Y, --repo=X/Y, -R X/Y; any github.com URL arg (`gh pr
# view https://github.com/o/r/pull/1`); `gh repo <action> OWNER/REPO` (and
# `gh repo list OWNER`); for `gh api` the first repos/<owner>/ or orgs/<owner>/
# path; else the cwd's origin remote. Owner-less commands (`gh api user`, `gh
# search`, `gh auth`, ... and anything with @me, which an installation token
# cannot resolve) stay empty on purpose and use the PAT.
_gh_auth_gh_owner() {
  local arg="" want=0 repo="" first="" second="" third="" owner="" path="" n=0
  for arg in "$@"; do
    case "$arg" in *@me*) return 0 ;; esac
  done
  # Commands that need permissions the App was not granted keep the PAT, even
  # with --repo: secrets, variables, rulesets, projects, org admin, and repo
  # administration (create/delete/edit/...). `gh repo list` with no owner is
  # viewer-scoped, which an installation token cannot answer.
  local p1="" p2="" p3="" pn=0
  for arg in "$@"; do
    case "$arg" in -*) continue ;; esac
    pn=$((pn + 1))
    case "$pn" in 1) p1="$arg" ;; 2) p2="$arg" ;; 3) p3="$arg" ;; *) break ;; esac
  done
  case "$p1" in secret|variable|ruleset|project|org) return 0 ;; esac
  # Repo access management (collaborators, invitations) needs the
  # Administration permission, which the App was not granted.
  if [ "$p1" = api ]; then
    for arg in "$@"; do
      case "$arg" in repos/*/collaborators*|/repos/*/collaborators*|repos/*/invitations*|/repos/*/invitations*) return 0 ;; esac
    done
  fi
  if [ "$p1" = repo ]; then
    case "$p2" in
      create|delete|edit|rename|archive|unarchive|fork|deploy-key) return 0 ;;
      list)   # owner given only if the arg right after `list` is not a flag
        local after="" seen=0
        for arg in "$@"; do
          if [ "$seen" = 1 ]; then after="$arg"; break; fi
          [ "$arg" = list ] && seen=1
        done
        case "$after" in ""|-*) return 0 ;; esac ;;
    esac
  fi
  for arg in "$@"; do
    if [ "$want" = 1 ]; then repo="$arg"; break; fi
    case "$arg" in
      --repo|-R) want=1; continue ;;
      --repo=*) repo="${arg#--repo=}"; break ;;
      -*) continue ;;
    esac
    n=$((n + 1))
    case "$n" in 1) first="$arg" ;; 2) second="$arg" ;; 3) third="$arg" ;; esac
  done
  if [ -n "$repo" ]; then
    case "$repo" in
      *://*|git@*:*) _gh_auth_owner_from_url "$repo"; return 0 ;;
    esac
    case "$repo" in */*/*) repo="${repo#*/}" ;; esac   # HOST/OWNER/REPO
    owner="${repo%%/*}"
    case "$owner" in ""|*[!A-Za-z0-9-]*) return 0 ;; esac
    printf '%s\n' "$owner"
    return 0
  fi
  for arg in "$@"; do
    case "$arg" in
      *://github.com/*) owner="$(_gh_auth_owner_from_url "$arg")"
        [ -z "$owner" ] || { printf '%s\n' "$owner"; return 0; } ;;
    esac
  done
  if [ "$first" = api ]; then
    for arg in "$@"; do
      case "$arg" in
        repos/*|/repos/*|orgs/*|/orgs/*)
          path="${arg#/}"; path="${path#*/}"; owner="${path%%/*}"
          case "$owner" in ""|*[!A-Za-z0-9-]*) owner="" ;; esac
          [ -z "$owner" ] || { printf '%s\n' "$owner"; return 0; }
          ;;
      esac
    done
    return 0
  fi
  case "$first" in
    search|auth|gist|status|codespace|config|alias|extension|ssh-key|gpg-key|"") return 0 ;;
  esac
  if [ "$first" = repo ] && [ -n "$third" ]; then
    case "$third" in
      */*) owner="${third%%/*}" ;;
      *) if [ "$second" = list ]; then owner="$third"; else return 0; fi ;;
    esac
    case "$owner" in ""|*[!A-Za-z0-9-]*) return 0 ;; esac
    printf '%s\n' "$owner"
    return 0
  fi
  _gh_auth_owner_from_remote origin
}

# gh_authed <gh-args...> — run gh with GH_TOKEN sourced fresh from disk for
# this call only. gh honors GH_TOKEN/GITHUB_TOKEN without touching or
# requiring ~/.config/gh/hosts.yml.
#
# Resolves the REAL gh binary via a PATH with the workspace bin/ dir
# stripped out. bin/gh (2026-09-01, Mnemosyne P-2) shadows plain `gh` on
# PATH so ad-hoc calls get authenticated automatically — but that means a
# bare `gh` call from inside this function used to resolve back to bin/gh
# itself, which sources this file and calls gh_authed again: infinite
# self-recursion, thousands of processes, box-wide fork() exhaustion
# (found live 2026-09-01, ~09:50 PDT, Pi load 38+, 98MB free). Never call
# bare `gh` from here again.
# Resolved lazily and non-fatally: `command -v gh` exits 1 on a host with no
# gh installed, and this assignment runs at SOURCE time under the callers'
# `set -e`, so on such a host every script that sources
# this file died at the source line with no output and rc=1, git-remote
# included, which needs no gh at all.
# $HOME/.local/bin is included for hosts with no writable /usr, where gh is
# installed per user.
# /opt/homebrew/{bin,sbin} is for Apple Silicon Homebrew: without them this
# resolver returned empty and every
# gh call on such a host answered 127 while a working binary sat on disk.
# Intel Homebrew needs no entry — it installs into /usr/local/bin, already
# listed. The workspace bin/ stays out, per the recursion note above.
_GH_AUTH_REAL_GH="$(PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/homebrew/bin:/opt/homebrew/sbin:$HOME/.local/bin" command -v gh || true)"
gh_authed() {
  local token owner
  if [ -z "$_GH_AUTH_REAL_GH" ]; then
    echo "gh-auth: no gh binary on this host (looked outside the workspace bin/ shim)" >&2
    return 127
  fi
  owner="$(_gh_auth_gh_owner "$@" || true)"
  token="$(_gh_auth_token "$owner")" || return 1
  register_secret "$token"
  GH_TOKEN="$token" "$_GH_AUTH_REAL_GH" "$@"
}
