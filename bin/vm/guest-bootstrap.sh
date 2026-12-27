#!/usr/bin/env bash
# Prepare a clean Ubuntu 24.04 guest (Lima or WSL2) for the Karakos setup wizard.
# Run as root. Safe to run again.
#   bin/vm/guest-bootstrap.sh [--progress-json] [--no-setup-server]
set -euo pipefail

PROGRESS_JSON=0
NO_SETUP_SERVER=0
for arg in "$@"; do
    case "$arg" in
        --progress-json) PROGRESS_JSON=1 ;;
        --no-setup-server) NO_SETUP_SERVER=1 ;;
        -h|--help)
            sed -n '2,4p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Unknown option: $arg." >&2
            exit 2
            ;;
    esac
done

KARAKOS_USER="${KARAKOS_USER:-karakos}"
KARAKOS_REPO_URL="${KARAKOS_REPO_URL:-https://github.com/mcarmody/karakos-package.git}"
KARAKOS_BRANCH="${KARAKOS_BRANCH:-main}"
APP_DIR="${KARAKOS_HOME:-/home/${KARAKOS_USER}/karakos}"
RETRY_COUNT=3
RETRY_DELAY="${KARAKOS_RETRY_DELAY:-2}"
KEYRINGS_DIR="${KARAKOS_KEYRINGS_DIR:-/etc/apt/keyrings}"
APT_SOURCES_DIR="${KARAKOS_APT_SOURCES_DIR:-/etc/apt/sources.list.d}"
LINGER_DIR="${KARAKOS_LINGER_DIR:-/var/lib/systemd/linger}"
CURRENT_STEP="init"
# Step lines go to the real stdout; the output of apt, npm and pip goes to stderr,
# so that a program can read every stdout line.
exec 3>&1 1>&2
# The new user cannot read the caller's directory (often /root).
cd /

APT_PACKAGES=(
    git jq curl ca-certificates openssl lsof psmisc
    python3 python3-venv python3-pip python3-dev build-essential python3-yaml dbus-user-session
    gh
)

json_escape() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\t'/\\t}"
    s="${s//$'\r'/\\r}"
    s="${s//$'\n'/ }"
    printf '%s' "$s"
}

emit() {
    local step="$1" status="$2" text="$3" percent="${4:-null}"
    if [ "$PROGRESS_JSON" = 1 ]; then
        local pct_json="null"
        if [ "$percent" != "null" ] && [ -n "$percent" ]; then
            pct_json="$percent"
        fi
        printf '{"step":"%s","status":"%s","text":"%s","percent":%s}\n' \
            "$(json_escape "$step")" \
            "$(json_escape "$status")" \
            "$(json_escape "$text")" \
            "$pct_json" >&3
    else
        printf '%s: %s\n' "$step" "$text" >&3
    fi
}

die() {
    local code="$1" msg="$2"
    if [ "$PROGRESS_JSON" = 1 ]; then
        emit "$CURRENT_STEP" "failed" "$msg" "null"
    fi
    printf '%s\n' "$msg" >&2
    exit "$code"
}

redact_url() {
    printf '%s' "$1" | sed -E 's#://[^/@]+@#://#'
}

sha256_file() {
    local f="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$f" | awk '{print $1}'
    else
        shasum -a 256 "$f" | awk '{print $1}'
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

retry_cmd() {
    local label="$1"
    shift
    local attempt=1
    local max_attempts=$((RETRY_COUNT + 1))
    while true; do
        if "$@"; then
            return 0
        fi
        if [ "$attempt" -ge "$max_attempts" ]; then
            return 1
        fi
        echo "Download failed for ${label}; retrying (${attempt}/${RETRY_COUNT})." >&2
        attempt=$((attempt + 1))
        if [ "$RETRY_DELAY" -gt 0 ] 2>/dev/null; then
            sleep "$RETRY_DELAY"
        fi
    done
}

run_as_user() {
    # runuser keeps root's environment: without HOME, npm, pip and git use /root and fail.
    runuser -u "$KARAKOS_USER" -- env HOME="$(user_home_dir)" USER="$KARAKOS_USER" LOGNAME="$KARAKOS_USER" "$@"
}

pkg_installed() {
    local status
    status="$(dpkg-query -W -f='${Status}\n' "$1" 2>/dev/null || true)"
    [ "$status" = "install ok installed" ]
}

user_home_dir() {
    local h=""
    if command -v getent >/dev/null 2>&1; then
        h="$(getent passwd "$KARAKOS_USER" 2>/dev/null | cut -d: -f6 || true)"
    fi
    printf '%s' "${h:-/home/${KARAKOS_USER}}"
}

# --- root check ---
CURRENT_STEP="check-root"
if [ "$(id -u)" -ne 0 ]; then
    die 1 "This script must be run as root."
fi

# --- 1. system packages ---
CURRENT_STEP="apt-packages"
MISSING_PKGS=()
for pkg in "${APT_PACKAGES[@]}"; do
    if ! pkg_installed "$pkg"; then
        MISSING_PKGS+=("$pkg")
    fi
done

if [ "${#MISSING_PKGS[@]}" -eq 0 ]; then
    emit "$CURRENT_STEP" "done" "Required system packages are already installed." 10
else
    emit "$CURRENT_STEP" "running" "Installing required system packages." 5
    export DEBIAN_FRONTEND=noninteractive
    retry_cmd "apt package index" apt-get update -qq \
        || die 5 "Could not update the Ubuntu package index after three retries."
    retry_cmd "system packages" apt-get install -y -qq --no-install-recommends "${MISSING_PKGS[@]}" \
        || die 5 "Could not install required system packages after three retries."
    emit "$CURRENT_STEP" "done" "Installed required system packages." 10
fi

# --- 2. Node 22 via signed NodeSource apt repo ---
CURRENT_STEP="node"
NODE_OK=0
if command -v node >/dev/null 2>&1; then
    NODE_VER="$(node --version 2>/dev/null || true)"
    if printf '%s' "$NODE_VER" | grep -qE '^v22\.'; then
        NODE_OK=1
    fi
fi

if [ "$NODE_OK" = 1 ]; then
    emit "$CURRENT_STEP" "done" "Node.js 22 is already installed." 25
else
    emit "$CURRENT_STEP" "running" "Installing Node.js 22 from NodeSource." 15
    mkdir -p "$KEYRINGS_DIR" "$APT_SOURCES_DIR"
    chmod 0755 "$KEYRINGS_DIR"
    KEY_PATH="${KEYRINGS_DIR}/nodesource.asc"
    SRC_PATH="${APT_SOURCES_DIR}/nodesource.list"
    retry_cmd "NodeSource signing key" \
        curl -fsSL "https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key" -o "$KEY_PATH" \
        || die 5 "Could not download the NodeSource signing key after three retries."
    chmod 0644 "$KEY_PATH"
    printf 'deb [signed-by=%s] https://deb.nodesource.com/node_22.x nodistro main\n' "$KEY_PATH" > "$SRC_PATH"
    chmod 0644 "$SRC_PATH"
    export DEBIAN_FRONTEND=noninteractive
    retry_cmd "NodeSource package index" apt-get update -qq \
        || die 5 "Could not refresh package sources for Node.js 22 after three retries."
    retry_cmd "Node.js 22 package" apt-get install -y -qq nodejs \
        || die 5 "Could not install Node.js 22 after three retries."
    emit "$CURRENT_STEP" "done" "Installed Node.js 22." 25
fi

# --- 3. Claude CLI ---
CURRENT_STEP="claude-cli"
if command -v claude >/dev/null 2>&1; then
    emit "$CURRENT_STEP" "done" "The Claude CLI is already installed." 40
else
    emit "$CURRENT_STEP" "running" "Installing the Claude CLI." 30
    retry_cmd "Claude CLI" npm install -g @anthropic-ai/claude-code \
        || die 5 "Could not install the Claude CLI after three retries."
    emit "$CURRENT_STEP" "done" "Installed the Claude CLI." 40
fi

# --- 4. karakos user + linger ---
CURRENT_STEP="user"
if id -u "$KARAKOS_USER" >/dev/null 2>&1; then
    USER_MSG="User ${KARAKOS_USER} already exists."
else
    emit "$CURRENT_STEP" "running" "Creating user ${KARAKOS_USER}." 45
    useradd --create-home --shell /bin/bash "$KARAKOS_USER" \
        || die 1 "Could not create the ${KARAKOS_USER} user."
    passwd -l "$KARAKOS_USER" >/dev/null 2>&1 || true
    USER_MSG="Created user ${KARAKOS_USER}."
fi

if [ ! -e "${LINGER_DIR}/${KARAKOS_USER}" ]; then
    loginctl enable-linger "$KARAKOS_USER" \
        || die 1 "Could not enable background services for ${KARAKOS_USER}."
fi
emit "$CURRENT_STEP" "done" "$USER_MSG" 50

# --- 5. clone repository ---
CURRENT_STEP="clone"
if [ -d "${APP_DIR}/.git" ]; then
    # An installation that did not finish may have stopped on a fault that is
    # fixed by now. After setup, versions change only through the upgrade.
    if [ ! -f "${APP_DIR}/config/.env" ]; then
        run_as_user git -C "$APP_DIR" fetch -q origin "$KARAKOS_BRANCH" \
            && run_as_user git -C "$APP_DIR" merge -q --ff-only FETCH_HEAD \
            || echo "Could not update the clone; going on with the version that is there." >&2
    fi
    emit "$CURRENT_STEP" "done" "Repository is already cloned at ${APP_DIR}." 60
else
    SAFE_URL="$(redact_url "$KARAKOS_REPO_URL")"
    emit "$CURRENT_STEP" "running" "Cloning ${SAFE_URL} (${KARAKOS_BRANCH})." 55
    mkdir -p "$(dirname "$APP_DIR")"
    chown "$KARAKOS_USER:$KARAKOS_USER" "$(dirname "$APP_DIR")" 2>/dev/null || true
    clone_once() {
        rm -rf "$APP_DIR"
        run_as_user git clone --branch "$KARAKOS_BRANCH" --single-branch "$KARAKOS_REPO_URL" "$APP_DIR"
    }
    retry_cmd "repository clone" clone_once \
        || die 5 "Could not clone the Karakos repository after three retries."
    emit "$CURRENT_STEP" "done" "Cloned repository to ${APP_DIR}." 60
fi

# --- 6. Python venv + requirements ---
CURRENT_STEP="python-venv"
if [ ! -x "${APP_DIR}/.venv/bin/python3" ]; then
    emit "$CURRENT_STEP" "running" "Creating Python environment." 65
    run_as_user python3 -m venv "${APP_DIR}/.venv" \
        || die 1 "Could not create the Python environment."
fi

REQ_FILE="${APP_DIR}/requirements.txt"
REQ_STAMP="${APP_DIR}/.venv/.requirements.sha256"
if [ -f "$REQ_FILE" ]; then
    REQ_HASH="$(sha256_file "$REQ_FILE")"
    if [ -f "$REQ_STAMP" ] && [ "$(cat "$REQ_STAMP")" = "$REQ_HASH" ]; then
        emit "$CURRENT_STEP" "done" "Python dependencies are already installed." 75
    else
        emit "$CURRENT_STEP" "running" "Installing Python dependencies." 70
        install_py_deps() {
            run_as_user "${APP_DIR}/.venv/bin/pip" install -q --upgrade pip \
                && run_as_user "${APP_DIR}/.venv/bin/pip" install -q -r "$REQ_FILE"
        }
        retry_cmd "Python dependencies" install_py_deps \
            || die 5 "Could not install Python dependencies after three retries."
        printf '%s\n' "$REQ_HASH" > "$REQ_STAMP"
        chown "$KARAKOS_USER:$KARAKOS_USER" "$REQ_STAMP" 2>/dev/null || true
        emit "$CURRENT_STEP" "done" "Installed Python dependencies." 75
    fi
else
    emit "$CURRENT_STEP" "done" "Python environment is ready." 75
fi

# --- 7. dashboard build ---
CURRENT_STEP="dashboard"
DASH_DIR="${APP_DIR}/dashboard"
if [ ! -d "$DASH_DIR" ]; then
    emit "$CURRENT_STEP" "done" "Dashboard directory not present; skipping build." 90
else
    DASH_HASH="$(dashboard_hash "$DASH_DIR")"
    DASH_STAMP="${DASH_DIR}/.next/.karakos-build.sha256"
    if [ -f "${DASH_DIR}/.next/BUILD_ID" ] && [ -f "$DASH_STAMP" ] && [ "$(cat "$DASH_STAMP")" = "$DASH_HASH" ]; then
        emit "$CURRENT_STEP" "done" "Dashboard is already built." 90
    else
        emit "$CURRENT_STEP" "running" "Building the dashboard." 80
        build_dashboard() {
            run_as_user bash -c 'cd "$1" && npm ci --no-audit --no-fund && npm run build' _ "$DASH_DIR"
        }
        retry_cmd "dashboard build" build_dashboard \
            || die 5 "Could not build the dashboard after three retries."
        mkdir -p "${DASH_DIR}/.next"
        printf '%s\n' "$DASH_HASH" > "$DASH_STAMP"
        chown "$KARAKOS_USER:$KARAKOS_USER" "$DASH_STAMP" 2>/dev/null || true
        emit "$CURRENT_STEP" "done" "Built the dashboard." 90
    fi
fi

# --- 8. setup server unit ---
CURRENT_STEP="setup-server"
if [ "$NO_SETUP_SERVER" = 1 ]; then
    emit "$CURRENT_STEP" "done" "Setup server skipped." 100
elif [ -f "${APP_DIR}/config/.env" ]; then
    emit "$CURRENT_STEP" "done" "Setup is already complete; setup server skipped." 100
elif [ ! -f "${APP_DIR}/bin/setup-server.py" ]; then
    emit "$CURRENT_STEP" "done" "setup server not in this version" 100
else
    UNIT_SRC="${APP_DIR}/vm/karakos-setup.service"
    [ -f "$UNIT_SRC" ] || die 1 "Setup server unit template is missing."
    USER_HOME="$(user_home_dir)"
    UNIT_DIR="${USER_HOME}/.config/systemd/user"
    mkdir -p "$UNIT_DIR"
    cp "$UNIT_SRC" "${UNIT_DIR}/karakos-setup.service"
    chmod 0644 "${UNIT_DIR}/karakos-setup.service"
    chown -R "$KARAKOS_USER:$KARAKOS_USER" "${USER_HOME}/.config" 2>/dev/null || true
    USER_UID="$(id -u "$KARAKOS_USER")"
    emit "$CURRENT_STEP" "running" "Starting the setup server." 95
    # Linger starts the user's service manager in the background: wait for it.
    systemctl start "user@${USER_UID}.service" 2>/dev/null || true
    for _ in $(seq 1 "${KARAKOS_BUS_WAIT:-30}"); do
        [ -S "/run/user/${USER_UID}/bus" ] && break
        sleep 1
    done
    run_as_user env \
        XDG_RUNTIME_DIR="/run/user/${USER_UID}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${USER_UID}/bus" \
        systemctl --user daemon-reload \
        || die 1 "Could not reload user services for ${KARAKOS_USER}."
    run_as_user env \
        XDG_RUNTIME_DIR="/run/user/${USER_UID}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${USER_UID}/bus" \
        systemctl --user enable --now karakos-setup.service \
        || die 1 "Could not start the setup server service."
    emit "$CURRENT_STEP" "done" "Started the setup server." 100
fi
