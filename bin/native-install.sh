#!/usr/bin/env bash
# Native (no-Docker) install for a dedicated host. Run from the checkout after
# ./setup.sh --native has written config/. Safe to re-run.
#   bin/native-install.sh [--skip-dashboard] [--no-start] [--prepare]
# --prepare builds the Python environment and the dashboard, then stops: it needs no config/.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/paths.sh"
cd "$WORKSPACE_ROOT"

SKIP_DASH=0; NO_START=0; PREPARE=0
for a in "$@"; do
    case "$a" in
        --skip-dashboard) SKIP_DASH=1 ;;
        --no-start) NO_START=1 ;;
        --prepare) PREPARE=1 ;;
        -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "native-install: unknown option $a" >&2; exit 2 ;;
    esac
done
say() { echo "==> $*"; }
die() { echo "native-install: $*" >&2; exit 1; }

# --- prerequisites ---
# Without KARAKOS_PYTHON, take python3 when its version fits, else a python3.12 or python3.11 beside it.
PY="${KARAKOS_PYTHON:-python3}"
if [ -z "${KARAKOS_PYTHON:-}" ]; then
    for cand in python3 python3.12 python3.11; do
        case "$("$cand" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" in
            3.11|3.12) PY="$cand"; break ;;
        esac
    done
fi
command -v "$PY" >/dev/null || die "python3 not found (3.11 or 3.12 needed)"
PYVER=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null) \
    || die "could not run $PY to read its version"
case "$PYVER" in
    3.11|3.12) ;;
    *) die "Python $PYVER is not supported; native mode needs Python 3.11 or 3.12 (a pinned dependency, fastembed 0.3.6, does not support 3.13). Install Python 3.12 (macOS: brew install python@3.12, or the installer from python.org), then run this again. If it is not on PATH, set KARAKOS_PYTHON=/path/to/python3.12" ;;
esac
command -v git >/dev/null || die "git not found"
command -v claude >/dev/null || die "the Claude CLI is not on PATH (npm install -g @anthropic-ai/claude-code)"
if [ "$SKIP_DASH" = 0 ]; then
    command -v node >/dev/null && command -v npm >/dev/null || die "node and npm are needed for the dashboard (or pass --skip-dashboard)"
fi
OS="$(uname -s)"
case "$OS" in
    Linux*)
        command -v systemctl >/dev/null || die "systemctl not found; native mode needs systemd"
        systemctl --user show-environment >/dev/null 2>&1 \
            || die "no systemd user session. On WSL enable systemd in /etc/wsl.conf; on a server run: loginctl enable-linger \$USER"
        ;;
    Darwin*)
        command -v launchctl >/dev/null || die "launchctl not found; native mode on macOS needs launchd"
        [ "$PREPARE" = 1 ] || launchctl print "gui/$(id -u)" >/dev/null 2>&1 \
            || die "the account $(id -un) is not signed in at this Mac's screen, so macOS will not start its services. Sign in to it at the Mac or over screen sharing, leave it signed in, then run this again"
        ;;
    *)
        die "unsupported OS: $OS"
        ;;
esac
[ "$PREPARE" = 1 ] || [ -f config/.env ] || die "config/.env missing; run ./setup.sh --native first"

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

# One hash over every dashboard source file: a changed page must rebuild even when the lockfile did not change.
dashboard_hash() {
    if command -v sha256sum >/dev/null 2>&1; then
        (cd "$1" && find . \( -name node_modules -o -name .next \) -prune -o -type f ! -name next-env.d.ts ! -name '*.tsbuildinfo' -print0 \
            | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}')
    else
        (cd "$1" && find . \( -name node_modules -o -name .next \) -prune -o -type f ! -name next-env.d.ts ! -name '*.tsbuildinfo' -print0 \
            | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256 | awk '{print $1}')
    fi
}

# --- python environment ---
say "Python environment (.venv)"
[ -x .venv/bin/python3 ] || "$PY" -m venv .venv
REQ_STAMP=".venv/.requirements.sha256"
REQ_HASH="$(sha256_file requirements.txt)"
if [ -f "$REQ_STAMP" ] && [ "$(cat "$REQ_STAMP")" = "$REQ_HASH" ]; then
    say "Python dependencies already installed; skipping"
else
    .venv/bin/pip install -q --upgrade pip
    .venv/bin/pip install -q -r requirements.txt
    printf '%s\n' "$REQ_HASH" > "$REQ_STAMP"
fi

# --- dashboard ---
if [ "$SKIP_DASH" = 0 ]; then
    say "Dashboard build"
    DASH_HASH="$(dashboard_hash dashboard)"
    DASH_STAMP="dashboard/.next/.karakos-build.sha256"
    if [ -f dashboard/.next/BUILD_ID ] && [ -f "$DASH_STAMP" ] && [ "$(cat "$DASH_STAMP")" = "$DASH_HASH" ]; then
        say "Dashboard already built; skipping"
    else
        (cd dashboard && npm ci --no-audit --no-fund && npm run build)
        mkdir -p dashboard/.next
        printf '%s\n' "$DASH_HASH" > "$DASH_STAMP"
    fi
fi

if [ "$PREPARE" = 1 ]; then
    say "Prepared. Setup comes next: ./setup.sh --native"
    exit 0
fi

# --- one-time setup the container entrypoint would do ---
bash bin/native-bootstrap.sh

# --- services ---
case "$OS" in
    Linux*)
        say "systemd user units"
        bash bin/native-service.sh install
        if [ "$NO_START" = 0 ]; then
            bash bin/native-service.sh restart
            say "Started. Logs: journalctl --user -u 'karakos-*' -f"
        else
            say "Installed, not started. Start with: bin/native-service.sh start"
        fi
        ;;
    Darwin*)
        say "launchd services"
        bash bin/native-service.sh install
        if [ "$NO_START" = 0 ]; then
            bash bin/native-service.sh restart
            say "Started. Logs: $WORKSPACE_ROOT/logs/native/"
        else
            say "Installed, not started. Start with: bin/native-service.sh start"
        fi
        echo "The services start when this account signs in."
        echo "After a restart, nothing runs until this account signs in."
        ;;
esac
