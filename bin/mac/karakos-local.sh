#!/usr/bin/env bash
# Karakos direct ("Local Install") controller for macOS.
# Usage:
#   karakos-local.sh create [--lan] [--branch REF] [--ask-folders LIST]
#                           [--progress-json]
#   karakos-local.sh start [--progress-json]
#   karakos-local.sh stop [--progress-json]
#   karakos-local.sh status [--json]
#   karakos-local.sh open
#   karakos-local.sh url
#   karakos-local.sh password
#   karakos-local.sh setup-url
#   karakos-local.sh logs
#   karakos-local.sh upgrade [--branch REF] [--progress-json]
#   karakos-local.sh uninstall [--yes] [--progress-json]
#
# Installs for the current account only: no account is made, sudo is never used.
#
# Exit codes:
#   0  done
#   2  usage error
#   4  not supported on this computer
#   5  download or checksum failure
#   1  anything else
#
# Keep to bash 3.2 syntax (macOS ships bash 3.2).

set -euo pipefail

# Pinned tools, downloaded into the state folder. No Homebrew and no
# administrator password. SHA-256 sums taken from the release pages of each
# project on 2026-12-27.
# Source: https://github.com/astral-sh/uv/releases/tag/0.14.0
UV_VERSION="0.14.0"
UV_SHA256_ARM64="9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"
UV_SHA256_X86_64="07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45"
# Source: https://nodejs.org/dist/v22.24.0/
NODE_VERSION="22.24.0"
NODE_SHA256_ARM64="3c50870c74752340f1413be9b5005f1b1d71dbbe8e1a890a9425568614a75b5b"
NODE_SHA256_X86_64="c31d8e8e0312aa534472f9bbc08745cc00df11ec32038a29a52c34a486478741"
# Source: https://github.com/jqlang/jq/releases/tag/jq-1.8.2
JQ_VERSION="1.8.2"
JQ_SHA256_ARM64="2d75340ba57a4b4b4c8708a21c2dc8e958a48aaa8bba13b27f77f6e4c0eca07e"
JQ_SHA256_X86_64="e94b266e3c26690550006abe63152b782280f4e14374accdf04cbde844f00bc0"
PYTHON_VERSION="3.12"
CLAUDE_PACKAGE="@anthropic-ai/claude-code"

SETUP_LABEL="io.karakos.setup"
ASK_LABEL="io.karakos.ask-folders"
# bin/native-service.sh owns these.
SERVICE_LABELS="org.karakos.agent-server org.karakos.relay org.karakos.dashboard org.karakos.scheduler org.karakos.browser-signin"

KARAKOS_REPO="${KARAKOS_REPO:-mcarmody/karakos-package}"
KARAKOS_REPO_URL="${KARAKOS_REPO_URL:-https://github.com/${KARAKOS_REPO}.git}"
DEFAULT_BRANCH="${KARAKOS_BRANCH:-main}"

strip_slashes() {
    local p="$1"
    while [ "${p%/}" != "$p" ] && [ "$p" != "/" ]; do p="${p%/}"; done
    printf '%s' "$p"
}

APP_DIR="$(strip_slashes "${KARAKOS_LOCAL_HOME:-${HOME}/karakos}")"
STATE_DIR="$(strip_slashes "${KARAKOS_LOCAL_STATE:-${HOME}/.karakos-local}")"
TOOLS_DIR="${STATE_DIR}/tools"
RUN_DIR="${STATE_DIR}/run"
LOG_DIR="${STATE_DIR}/logs"
CLAUDE_DIR="${STATE_DIR}/claude"
MARKER="${STATE_DIR}/installed-by-karakos"
PLIST_DIR="${KARAKOS_LAUNCHD_DIR:-${HOME}/Library/LaunchAgents}"
SETUP_PLIST="${PLIST_DIR}/${SETUP_LABEL}.plist"
# The system half of PATH; tests put their stubs in front of it.
SYSTEM_PATH="${KARAKOS_LOCAL_SYSTEM_PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"

# Every command gets our own tools and nothing from a shell profile.
export PATH="${TOOLS_DIR}/claude/bin:${TOOLS_DIR}/node/bin:${TOOLS_DIR}/bin:${SYSTEM_PATH}"
# Karakos's agents get a Claude folder of their own, so that the person's
# instructions, hooks and plugins in ~/.claude are neither loaded nor changed.
export CLAUDE_CONFIG_DIR="$CLAUDE_DIR"
export KARAKOS_LAUNCHD_DIR="$PLIST_DIR"
# Caches stay in the state folder.
export UV_PYTHON_INSTALL_DIR="${TOOLS_DIR}/python"
export UV_CACHE_DIR="${TOOLS_DIR}/uv-cache"
export UV_NO_CONFIG=1
export PIP_CACHE_DIR="${TOOLS_DIR}/pip-cache"
export npm_config_cache="${TOOLS_DIR}/npm-cache"
export npm_config_update_notifier=false
export NEXT_TELEMETRY_DISABLED=1
if [ -f "${TOOLS_DIR}/python-path" ]; then
    KARAKOS_PYTHON="$(cat "${TOOLS_DIR}/python-path")"
    export KARAKOS_PYTHON
fi

PROGRESS_JSON=0
FAILURE_REPORTED=0
CURRENT_STEP="init"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT_PATH="${SCRIPT_DIR}/$(basename "$0")"

# Progress and results go to the real stdout, also after stdout is redirected.
exec 3>&1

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
    CURRENT_STEP="$step"
    if [ "$PROGRESS_JSON" = 1 ]; then
        printf '{"step":"%s","status":"%s","text":"%s","percent":%s}\n' \
            "$(json_escape "$step")" \
            "$(json_escape "$status")" \
            "$(json_escape "$text")" \
            "$percent" >&3
    else
        printf '%s\n' "$text" >&3
    fi
}

die() {
    local code="$1" msg="$2" step="${3:-$CURRENT_STEP}"
    FAILURE_REPORTED=1
    if [ "$PROGRESS_JSON" = 1 ]; then
        emit "$step" "failed" "$msg" "null"
    fi
    printf 'Error: %s\n' "$msg" >&2
    exit "$code"
}

# A command that fails on its own must still end with a "failed" line.
on_exit() {
    local rc=$?
    if [ "$rc" != 0 ] && [ "$FAILURE_REPORTED" = 0 ] && [ "$PROGRESS_JSON" = 1 ]; then
        emit "$CURRENT_STEP" "failed" "A step did not finish. Check the internet connection, then try again. Finished steps are kept." "null"
    fi
}
trap on_exit EXIT

# Keep stdout for the lines above: everything that tools print goes to stderr.
tools_to_stderr() {
    exec 1>&2
}

usage() {
    sed -n '2,17p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'
}

check_platform() {
    local os ver major machine
    CURRENT_STEP="platform"
    os="$(uname -s)"
    if [ "$os" != "Darwin" ]; then
        die 4 "This installer command is for macOS only (found ${os})." "platform"
    fi
    if ! command -v sw_vers >/dev/null 2>&1; then
        die 4 "Could not determine the macOS version (sw_vers not found)." "platform"
    fi
    ver="$(sw_vers -productVersion)"
    major="${ver%%.*}"
    case "$major" in
        ''|*[!0-9]*) die 4 "Could not read the macOS version (${ver})." "platform" ;;
    esac
    if [ "$major" -lt 13 ]; then
        die 4 "Karakos requires macOS 13 or later (this computer has macOS ${ver})." "platform"
    fi
    machine="$(uname -m)"
    case "$machine" in
        arm64|x86_64) ;;
        *) die 4 "Unsupported processor: ${machine}." "platform" ;;
    esac
}

# The path with links resolved. The last part need not exist.
real_path() {
    local p="$1"
    if [ -d "$p" ]; then
        (cd "$p" && pwd -P)
    elif [ -d "$(dirname "$p")" ]; then
        printf '%s/%s\n' "$(cd "$(dirname "$p")" && pwd -P)" "$(basename "$p")"
    else
        printf '%s\n' "$p"
    fi
}

# True when APP_DIR is the folder that this installer made.
owns_app() {
    [ -f "$MARKER" ] && [ -d "$APP_DIR" ] && [ "$(cat "$MARKER")" = "$(real_path "$APP_DIR")" ]
}

setup_done() {
    [ -f "${APP_DIR}/config/.env" ] && [ -f "${PLIST_DIR}/org.karakos.agent-server.plist" ]
}

# The checkout that a generated org.karakos plist runs from (the word after --home).
plist_checkout() {
    sed -n '/<string>--home<\/string>/{
n
s/.*<string>\(.*\)<\/string>.*/\1/p
}' "$1" 2>/dev/null | sed -e 's/&lt;/</g' -e 's/&gt;/>/g' -e 's/&amp;/\&/g'
}

launchd_domain() {
    local uid
    uid="$(id -u)"
    if launchctl print "gui/$uid" >/dev/null 2>&1; then
        printf '%s\n' "gui/$uid"
    else
        printf '%s\n' "user/$uid"
    fi
}

job_loaded() {
    launchctl print "$(launchd_domain)/$1" >/dev/null 2>&1
}

job_state() {
    local out
    out="$(launchctl print "$(launchd_domain)/$1" 2>/dev/null)" || return 1
    printf '%s\n' "$out" | sed -n 's/^[[:space:]]*state = //p' | sed -n '1p'
}

# Unload a job and wait for it to be gone. 1 when it stays loaded.
job_stop() {
    local label="$1" domain waited=0 limit="${KARAKOS_LOCAL_STOP_WAIT:-15}"
    domain="$(launchd_domain)"
    launchctl print "$domain/$label" >/dev/null 2>&1 || return 0
    launchctl bootout "$domain/$label" >/dev/null 2>&1 || true
    while launchctl print "$domain/$label" >/dev/null 2>&1; do
        [ "$waited" -lt "$limit" ] || return 1
        sleep 1
        waited=$((waited + 1))
    done
    return 0
}

sha256_file() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        die 1 "Neither shasum nor sha256sum is available."
    fi
}

# Three retries after the first try.
retry() {
    local attempt=1 delay="${KARAKOS_RETRY_DELAY:-2}"
    while true; do
        if "$@"; then
            return 0
        fi
        [ "$attempt" -le 3 ] || return 1
        echo "That did not work; trying again (${attempt} of 3)." >&2
        attempt=$((attempt + 1))
        sleep "$delay"
    done
}

fetch_once() {
    rm -f "$2"
    curl -fsSL -o "$2" "$1"
}

# download <label> <url> <sha256> <file>: a file with a wrong sum is removed.
download() {
    local label="$1" url="$2" expected="$3" dest="$4"
    emit "downloads" "running" "Downloading ${label}." "$CURRENT_PERCENT"
    if ! retry fetch_once "$url" "$dest"; then
        rm -f "$dest"
        die 5 "Could not download ${label}. Check the internet connection, then try again." "downloads"
    fi
    if [ "$(sha256_file "$dest")" != "$expected" ]; then
        rm -f "$dest"
        die 5 "The downloaded ${label} failed the checksum check. Stopping for safety." "downloads"
    fi
}

# unpack <archive> <dir>: the archive's one top folder is left out.
unpack() {
    rm -rf "$2"
    mkdir -p "$2"
    tar -xzf "$1" -C "$2" --strip-components 1 || die 5 "Could not unpack a download." "downloads"
}

install_claude() {
    npm install -g --prefix "${TOOLS_DIR}/claude" "$CLAUDE_PACKAGE"
}

ensure_downloads() {
    local arch uv_asset node_arch jq_asset uv_sha node_sha jq_sha cache
    case "$(uname -m)" in
        arm64)
            arch="arm64"
            uv_asset="uv-aarch64-apple-darwin.tar.gz"; uv_sha="$UV_SHA256_ARM64"
            node_arch="arm64"; node_sha="$NODE_SHA256_ARM64"
            jq_asset="jq-macos-arm64"; jq_sha="$JQ_SHA256_ARM64"
            ;;
        *)
            arch="x86_64"
            uv_asset="uv-x86_64-apple-darwin.tar.gz"; uv_sha="$UV_SHA256_X86_64"
            node_arch="x64"; node_sha="$NODE_SHA256_X86_64"
            jq_asset="jq-macos-amd64"; jq_sha="$JQ_SHA256_X86_64"
            ;;
    esac
    cache="${TOOLS_DIR}/downloads"
    mkdir -p "$cache" "${TOOLS_DIR}/bin"

    CURRENT_PERCENT=10
    if [ ! -x "${TOOLS_DIR}/bin/uv" ] || [ ! -f "${TOOLS_DIR}/.uv-${UV_VERSION}-${arch}" ]; then
        download "uv ${UV_VERSION}" \
            "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${uv_asset}" \
            "$uv_sha" "${cache}/${uv_asset}"
        unpack "${cache}/${uv_asset}" "${cache}/uv.unpack"
        mv -f "${cache}/uv.unpack/uv" "${TOOLS_DIR}/bin/uv"
        chmod 0755 "${TOOLS_DIR}/bin/uv"
        rm -rf "${cache}/uv.unpack" "${cache:?}/${uv_asset}"
        : > "${TOOLS_DIR}/.uv-${UV_VERSION}-${arch}"
    fi

    CURRENT_PERCENT=14
    if [ ! -x "${TOOLS_DIR}/node/bin/node" ] || [ ! -f "${TOOLS_DIR}/.node-${NODE_VERSION}-${arch}" ]; then
        local node_asset="node-v${NODE_VERSION}-darwin-${node_arch}.tar.gz"
        download "Node.js ${NODE_VERSION}" \
            "https://nodejs.org/dist/v${NODE_VERSION}/${node_asset}" \
            "$node_sha" "${cache}/${node_asset}"
        unpack "${cache}/${node_asset}" "${cache}/node.unpack"
        rm -rf "${TOOLS_DIR}/node"
        mv "${cache}/node.unpack" "${TOOLS_DIR}/node"
        rm -f "${cache:?}/${node_asset}"
        : > "${TOOLS_DIR}/.node-${NODE_VERSION}-${arch}"
    fi
    # npm's own settings file: an upgrade that an agent starts later must install
    # into the Claude CLI's folder, not into Node's.
    if [ -d "${TOOLS_DIR}/node/lib/node_modules/npm" ]; then
        printf 'prefix=%s\ncache=%s\nupdate-notifier=false\n' \
            "${TOOLS_DIR}/claude" "${TOOLS_DIR}/npm-cache" \
            > "${TOOLS_DIR}/node/lib/node_modules/npm/npmrc"
    fi

    CURRENT_PERCENT=18
    if [ ! -x "${TOOLS_DIR}/bin/jq" ] || [ ! -f "${TOOLS_DIR}/.jq-${JQ_VERSION}-${arch}" ]; then
        download "jq ${JQ_VERSION}" \
            "https://github.com/jqlang/jq/releases/download/jq-${JQ_VERSION}/${jq_asset}" \
            "$jq_sha" "${cache}/${jq_asset}"
        mv -f "${cache}/${jq_asset}" "${TOOLS_DIR}/bin/jq"
        chmod 0755 "${TOOLS_DIR}/bin/jq"
        : > "${TOOLS_DIR}/.jq-${JQ_VERSION}-${arch}"
    fi

    local py find_python
    # --system --no-project: without them uv also returns a .venv that it finds nearby.
    find_python="uv python find --system --no-project --managed-python ${PYTHON_VERSION}"
    py="$(cd "$TOOLS_DIR" && $find_python 2>/dev/null)" || py=""
    case "$py" in
        "${TOOLS_DIR}"/*|"$(real_path "$TOOLS_DIR")"/*) ;;
        *) py="" ;;
    esac
    if [ -z "$py" ] || [ ! -x "$py" ]; then
        emit "downloads" "running" "Downloading Python ${PYTHON_VERSION}." 22
        retry uv python install "$PYTHON_VERSION" --no-bin \
            || die 5 "Could not download Python ${PYTHON_VERSION}. Check the internet connection, then try again." "downloads"
        py="$(cd "$TOOLS_DIR" && $find_python)" \
            || die 1 "Python ${PYTHON_VERSION} was downloaded but cannot be found." "downloads"
    fi
    printf '%s\n' "$py" > "${TOOLS_DIR}/python-path"
    export KARAKOS_PYTHON="$py"

    # Always our own copy, also when the account has one.
    if [ ! -x "${TOOLS_DIR}/claude/bin/claude" ]; then
        emit "downloads" "running" "Downloading the Claude program." 30
        retry install_claude \
            || die 5 "Could not download the Claude program. Check the internet connection, then try again." "downloads"
    fi
}

ensure_command_line_tools() {
    local interval="${KARAKOS_LOCAL_TOOLS_INTERVAL:-10}" limit="${KARAKOS_LOCAL_TOOLS_WAIT:-3600}" waited=0
    CURRENT_STEP="tools"
    if ! xcode-select -p >/dev/null 2>&1; then
        xcode-select --install >/dev/null 2>&1 || true
        emit "tools" "running" "macOS asks to install its command line tools. Choose Install in that window." 4
        until xcode-select -p >/dev/null 2>&1; do
            [ "$waited" -lt "$limit" ] \
                || die 1 "The command line tools from Apple are missing. Install them, then try again." "tools"
            sleep "$interval"
            waited=$((waited + interval))
        done
    fi
    emit "tools" "done" "The command line tools from Apple are here." 8
}

cleanup_ask_job() {
    job_stop "$ASK_LABEL" || true
    rm -f "${RUN_DIR}/${ASK_LABEL}.plist"
}

# macOS gives its permission to the program that asks, so the program that later
# runs the agents (this Python) asks, from a launchd job like theirs.
ask_folders() {
    local list="$1" stamp="${STATE_DIR}/folders-asked" plist="${RUN_DIR}/${ASK_LABEL}.plist"
    local done_file="${RUN_DIR}/ask-folders.done" waited=0 limit="${KARAKOS_LOCAL_ASK_WAIT:-120}"
    CURRENT_STEP="folder-questions"
    if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$list" ]; then
        emit "folder-questions" "done" "macOS has asked about your folders." 42
        return 0
    fi
    emit "folder-questions" "running" "macOS may ask if python3.12 may open your folders. Answer each question." 36
    rm -f "$done_file"
    job_stop "$ASK_LABEL" || true
    "$KARAKOS_PYTHON" - "$plist" "$ASK_LABEL" "$done_file" "$list" <<'PYEOF'
import os, plistlib, sys
out, label, done, folders = sys.argv[1:5]
code = (
    "import os, sys\n"
    "for name in sys.argv[2:]:\n"
    "    try:\n"
    "        os.listdir(os.path.join(os.environ['HOME'], name))\n"
    "    except OSError:\n"
    "        pass\n"
    "open(sys.argv[1], 'w').close()\n"
)
job = {
    "Label": label,
    "ProgramArguments": [os.environ["KARAKOS_PYTHON"], "-c", code, done] + folders.split(","),
    "EnvironmentVariables": {"HOME": os.environ["HOME"]},
    "RunAtLoad": True,
    "ProcessType": "Interactive",
}
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "wb") as handle:
    plistlib.dump(job, handle)
PYEOF
    trap 'cleanup_ask_job; exit 1' TERM INT
    if launchctl bootstrap "$(launchd_domain)" "$plist" >&2; then
        while [ ! -e "$done_file" ] && [ "$waited" -lt "$limit" ]; do
            sleep 1
            waited=$((waited + 1))
        done
    fi
    # A refusal is an answer too: nothing here ever stops the installation.
    [ ! -e "$done_file" ] || printf '%s' "$list" > "$stamp"
    cleanup_ask_job
    trap - TERM INT
    rm -f "$done_file"
    emit "folder-questions" "done" "macOS has asked about your folders." 42
}

clone_once() {
    rm -rf "${STATE_DIR}/clone.tmp"
    git clone -q --branch "$1" "$KARAKOS_REPO_URL" "${STATE_DIR}/clone.tmp"
}

ensure_clone() {
    local branch="$1"
    CURRENT_STEP="clone"
    if owns_app; then
        [ -d "${APP_DIR}/.git" ] \
            || die 1 "The karakos folder in your home folder is damaged. Uninstall Karakos, then install it again." "clone"
        # An installation that did not finish may have stopped on a fault that is
        # fixed by now. After setup, versions change only through the upgrade.
        if [ ! -f "${APP_DIR}/config/.env" ]; then
            git -C "$APP_DIR" fetch -q origin "$branch" \
                && git -C "$APP_DIR" merge -q --ff-only FETCH_HEAD \
                || echo "Could not update the clone; going on with the version that is there." >&2
        fi
    else
        emit "clone" "running" "Downloading the Karakos files." 45
        retry clone_once "$branch" \
            || die 5 "Could not download the Karakos files. Check the internet connection, then try again." "clone"
        mv "${STATE_DIR}/clone.tmp" "$APP_DIR"
        real_path "$APP_DIR" > "$MARKER"
    fi
    emit "clone" "done" "Karakos files downloaded." 50
}

# The drafts of the setup pages: with --lan, "open the dashboard from other
# devices" starts switched on, as it does with the other installers.
# Prints "changed" when the file was written.
setup_drafts() {
    local lan="$1" stamp="${STATE_DIR}/lan"
    [ "$lan" = 1 ] || [ -f "$stamp" ] || return 0
    "${APP_DIR}/.venv/bin/python3" - "${HOME}/.config/karakos-setup" "$lan" <<'PYEOF'
import json, os, sys
folder, lan = sys.argv[1], sys.argv[2] == "1"
path = os.path.join(folder, "answers.json")
try:
    with open(path, encoding="utf-8") as handle:
        values = json.load(handle)
except (OSError, ValueError):
    values = {}
before = dict(values)
if lan:
    values["dashboard_lan"] = "true"
else:
    values.pop("dashboard_lan", None)
if values != before:
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(values, handle)
    print("changed")
PYEOF
    if [ "$lan" = 1 ]; then
        : > "$stamp"
    else
        rm -f "$stamp"
    fi
}

# A LaunchAgent with the meaning of vm/karakos-setup.service.
write_setup_plist() {
    "${APP_DIR}/.venv/bin/python3" - "$1" "$SETUP_LABEL" "$APP_DIR" "$RUN_DIR" "$LOG_DIR" "$2" <<'PYEOF'
import os, plistlib, sys
out, label, app, run, logs, bind = sys.argv[1:7]
env = {
    "PATH": os.path.join(app, ".venv", "bin") + ":" + os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "WORKSPACE_ROOT": app,
    "KARAKOS_HOME": app,
    "XDG_RUNTIME_DIR": run,
    "KARAKOS_DASHBOARD_BIND": bind,
    # Do nothing at the next login, once Karakos is set up.
    "KARAKOS_SETUP_ONCE": "1",
}
for name in ("KARAKOS_PYTHON", "CLAUDE_CONFIG_DIR", "PIP_CACHE_DIR", "npm_config_cache",
             "npm_config_update_notifier", "NEXT_TELEMETRY_DISABLED", "KARAKOS_LAUNCHD_DIR"):
    env[name] = os.environ[name]
log = os.path.join(logs, "setup.log")
job = {
    "Label": label,
    "ProgramArguments": [os.path.join(app, ".venv", "bin", "python3"),
                         os.path.join(app, "bin", "setup-server.py")],
    "WorkingDirectory": app,
    "EnvironmentVariables": env,
    "RunAtLoad": True,
    "KeepAlive": {"SuccessfulExit": False},
    "AbandonProcessGroup": True,
    "ThrottleInterval": 10,
    "Umask": 63,  # decimal for octal 077
    "StandardOutPath": log,
    "StandardErrorPath": log,
}
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "wb") as handle:
    plistlib.dump(job, handle)
os.chmod(out, 0o600)
PYEOF
}

start_setup_server() {
    local lan="$1" bind="127.0.0.1" new="${RUN_DIR}/${SETUP_LABEL}.plist.new"
    local url_file="${RUN_DIR}/karakos-setup.url" drafts waited=0 limit="${KARAKOS_SETUP_WAIT:-60}"
    CURRENT_STEP="setup-server"
    if [ -f "${APP_DIR}/config/.env" ]; then
        # Setup wrote the settings but never reached the services: finish that.
        if ! setup_done; then
            emit "setup-server" "running" "Starting Karakos." 92
            KARAKOS_HOME="$APP_DIR" WORKSPACE_ROOT="$APP_DIR" \
                bash "${APP_DIR}/bin/native-install.sh" \
                || die 1 "Karakos could not be started. Run create again: it goes on where it stopped." "setup-server"
        fi
        emit "setup-server" "done" "Setup is already complete." 95
        return 0
    fi
    [ "$lan" != 1 ] || bind="0.0.0.0"
    mkdir -p "$PLIST_DIR"
    drafts="$(setup_drafts "$lan")"
    write_setup_plist "$new" "$bind"
    emit "setup-server" "running" "Starting the setup page." 92
    if [ -z "$drafts" ] && cmp -s "$new" "$SETUP_PLIST" && job_loaded "$SETUP_LABEL" && [ -e "$url_file" ]; then
        rm -f "$new"
    else
        job_stop "$SETUP_LABEL" || die 1 "The setup page could not be restarted." "setup-server"
        mv -f "$new" "$SETUP_PLIST"
        rm -f "$url_file" "${RUN_DIR}/karakos-setup.sock"
        launchctl bootstrap "$(launchd_domain)" "$SETUP_PLIST" >&2 \
            || die 1 "The setup page could not be started." "setup-server"
    fi
    while [ ! -e "$url_file" ]; do
        [ "$waited" -lt "$limit" ] \
            || die 1 "The setup page did not start. Run create again: it goes on where it stopped." "setup-server"
        sleep 1
        waited=$((waited + 1))
    done
    emit "setup-server" "done" "The setup page is ready." 95
}

check_free_space() {
    local kb
    # A finished installation needs no room for another one.
    [ ! -f "${APP_DIR}/config/.env" ] || return 0
    kb="$(df -Pk "$HOME" 2>/dev/null | awk 'NR==2 {print $4}')" || kb=""
    case "$kb" in
        ''|*[!0-9]*) return 0 ;;
    esac
    if [ "$kb" -lt $((8 * 1048576)) ]; then
        die 1 "Karakos needs at least 8 GB of free space. Delete some files you no longer need, then try again." "platform"
    fi
}

check_folder_is_ours() {
    local plist other
    if [ -e "$APP_DIR" ] || [ -L "$APP_DIR" ]; then
        if [ -L "$APP_DIR" ] || ! owns_app; then
            die 1 "There is already a folder named karakos in your home folder, and this installer did not make it. Rename it, then try again." "platform"
        fi
    fi
    for plist in "${PLIST_DIR}"/org.karakos.*.plist; do
        [ -e "$plist" ] || continue
        other="$(plist_checkout "$plist")"
        [ -n "$other" ] || continue
        if [ "$(real_path "$other")" != "$(real_path "$APP_DIR")" ]; then
            die 1 "Karakos already runs from ${other} in this account. Uninstall that one first, then try again." "platform"
        fi
    done
}

cmd_create() {
    local lan=0 branch="$DEFAULT_BRANCH" folders="" ask=0 rest name

    while [ $# -gt 0 ]; do
        case "$1" in
            --lan)           lan=1; shift ;;
            --branch)        branch="${2:?--branch needs a value}"; shift 2 ;;
            --branch=*)      branch="${1#--branch=}"; shift ;;
            --ask-folders)   [ $# -ge 2 ] || die 2 "--ask-folders needs a list" "args"
                             ask=1; folders="$2"; shift 2 ;;
            --ask-folders=*) ask=1; folders="${1#--ask-folders=}"; shift ;;
            --progress-json) PROGRESS_JSON=1; shift ;;
            -h|--help)       usage; exit 0 ;;
            *) die 2 "Unknown option for create: $1" "args" ;;
        esac
    done
    if [ "$ask" = 1 ]; then
        rest="${folders},"
        while [ -n "$rest" ]; do
            name="${rest%%,*}"
            rest="${rest#*,}"
            case "$name" in
                Desktop|Documents|Downloads) ;;
                *) die 2 "--ask-folders takes only Desktop, Documents and Downloads." "args" ;;
            esac
        done
    fi
    tools_to_stderr

    # 1. platform
    check_platform
    case "${APP_DIR}${STATE_DIR}" in
        *[[:space:]]*) die 1 "The path to your home folder has a space in it, and Karakos cannot be installed there." "platform" ;;
    esac
    check_folder_is_ours
    check_free_space
    mkdir -p "$STATE_DIR" "$TOOLS_DIR" "$RUN_DIR" "${STATE_DIR}/bin" "$LOG_DIR" "$CLAUDE_DIR"
    chmod 0700 "$STATE_DIR" "$RUN_DIR" "$CLAUDE_DIR"
    if [ "$SCRIPT_PATH" != "${STATE_DIR}/bin/karakos-local.sh" ]; then
        cp "$SCRIPT_PATH" "${STATE_DIR}/bin/karakos-local.sh"
        chmod 0755 "${STATE_DIR}/bin/karakos-local.sh"
    fi
    emit "platform" "done" "This Mac can run Karakos." 2

    # 2. tools
    ensure_command_line_tools

    # 3. downloads
    ensure_downloads
    emit "downloads" "done" "The parts Karakos needs are downloaded and checked." 34

    # 4. folder questions
    if [ "$ask" = 1 ]; then
        ask_folders "$folders"
    fi

    # 5. clone
    ensure_clone "$branch"

    # 6. prepare
    if ! setup_done; then
        emit "prepare" "running" "Preparing the agents and the dashboard. This takes a few minutes." 55
        retry env "KARAKOS_HOME=${APP_DIR}" "WORKSPACE_ROOT=${APP_DIR}" \
            bash "${APP_DIR}/bin/native-install.sh" --prepare \
            || die 5 "Karakos could not be prepared. Check the internet connection, then try again." "prepare"
    fi
    emit "prepare" "done" "The agents and the dashboard are ready." 90

    # 7. setup server
    start_setup_server "$lan"

    emit "create" "done" "Karakos is installed." 100
}

require_installed() {
    owns_app || die 1 "Karakos is not installed. Run create first." "$1"
}

cmd_start() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for start: $1" "args" ;;
        esac
    done
    tools_to_stderr
    check_platform
    require_installed "start"
    emit "start" "running" "Starting Karakos." 20
    if setup_done; then
        KARAKOS_HOME="$APP_DIR" WORKSPACE_ROOT="$APP_DIR" bash "${APP_DIR}/bin/native-service.sh" start \
            || die 1 "Karakos did not start." "start"
    else
        [ -f "$SETUP_PLIST" ] || die 1 "The installation did not finish. Run create again." "start"
        if ! job_loaded "$SETUP_LABEL"; then
            launchctl bootstrap "$(launchd_domain)" "$SETUP_PLIST" \
                || die 1 "The setup page could not be started." "start"
        elif [ "$(job_state "$SETUP_LABEL")" != "running" ]; then
            launchctl kickstart "$(launchd_domain)/${SETUP_LABEL}" \
                || die 1 "The setup page could not be started." "start"
        fi
    fi
    emit "start" "done" "Karakos is running." 100
}

cmd_stop() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for stop: $1" "args" ;;
        esac
    done
    tools_to_stderr
    check_platform
    require_installed "stop"
    emit "stop" "running" "Stopping Karakos." 20
    job_stop "$SETUP_LABEL" || die 1 "Could not stop the setup page." "stop"
    if setup_done; then
        KARAKOS_HOME="$APP_DIR" WORKSPACE_ROOT="$APP_DIR" bash "${APP_DIR}/bin/native-service.sh" stop \
            || die 1 "Could not stop Karakos." "stop"
        ! job_loaded "org.karakos.agent-server" || die 1 "Could not stop Karakos." "stop"
    fi
    emit "stop" "done" "Karakos is stopped." 100
}

host_memory_gib() {
    local bytes
    bytes="$(sysctl -n hw.memsize 2>/dev/null || true)"
    case "$bytes" in
        ''|*[!0-9]*) printf '%s\n' 8 ;;
        *) printf '%s\n' $((bytes / 1073741824)) ;;
    esac
}

host_cpus() {
    local n
    n="$(sysctl -n hw.ncpu 2>/dev/null || true)"
    case "$n" in
        ''|*[!0-9]*) printf '%s\n' 2 ;;
        *) printf '%s\n' "$n" ;;
    esac
}

host_disk_free_gib() {
    local kb
    kb="$(df -Pk "$HOME" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
    case "$kb" in
        ''|*[!0-9]*) printf '%s\n' 0 ;;
        *) printf '%s\n' $((kb / 1048576)) ;;
    esac
}

# Reads files and asks launchd only: it never calls git or python3, which open
# the window of the command line tools when those are missing.
cmd_status() {
    local as_json=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --json) as_json=1; shift ;;
            *) die 2 "Unknown option for status: $1" "args" ;;
        esac
    done

    local state="absent" done_="false" dashboard_url="" version="" port="" job
    if owns_app; then
        if setup_done; then
            done_="true"
            port="$(sed -n 's/^DASHBOARD_PORT=//p' "${APP_DIR}/config/.env" 2>/dev/null | sed -n '$p' | tr -d " \"'\r")"
            case "$port" in
                ''|*[!0-9]*) port="3000" ;;
            esac
            dashboard_url="http://127.0.0.1:${port}"
            if job="$(job_state "org.karakos.agent-server")"; then
                state="starting"
                [ "$job" != "running" ] || state="running"
            else
                state="stopped"
            fi
        elif job_loaded "$SETUP_LABEL"; then
            state="running"
        else
            state="stopped"
        fi
        if [ -f "${APP_DIR}/VERSION" ]; then
            version="$(tr -d ' \r\n' < "${APP_DIR}/VERSION" 2>/dev/null || true)"
        fi
    fi

    # The sizes mean nothing here; the app reads one shape from both scripts.
    local h_mem h_cpus h_disk
    h_mem="$(host_memory_gib)"
    h_cpus="$(host_cpus)"
    h_disk="$(host_disk_free_gib)"

    if [ "$as_json" = 1 ]; then
        printf '{"state":"%s","setup_done":%s,"dashboard_url":"%s","version":"%s","defaults":{"memory":%d,"disk":%d,"cpus":%d},"host":{"memory":%d,"disk_free":%d,"cpus":%d}}\n' \
            "$(json_escape "$state")" \
            "$done_" \
            "$(json_escape "$dashboard_url")" \
            "$(json_escape "$version")" \
            4 30 2 \
            "$h_mem" "$h_disk" "$h_cpus"
    else
        printf 'State: %s\n' "$state"
        printf 'Setup done: %s\n' "$done_"
        [ -z "$dashboard_url" ] || printf 'Dashboard: %s\n' "$dashboard_url"
        [ -z "$version" ] || printf 'Version: %s\n' "$version"
    fi
}

cmd_url() {
    local status_json url
    status_json="$(cmd_status --json)"
    url="$(printf '%s' "$status_json" | sed -n 's/.*"dashboard_url":"\([^"]*\)".*/\1/p')"
    [ -n "$url" ] || die 1 "No dashboard address is available yet." "url"
    printf '%s\n' "$url"
}

cmd_open() {
    local url
    url="$(cmd_url)"
    if command -v open >/dev/null 2>&1; then
        open "$url"
    else
        printf 'Open this address in your browser: %s\n' "$url"
    fi
}

cmd_setup_url() {
    local url
    check_platform
    require_installed "setup-url"
    url="$(XDG_RUNTIME_DIR="$RUN_DIR" PATH="${APP_DIR}/.venv/bin:${PATH}" \
        bash "${APP_DIR}/bin/vm/guest-setup-url.sh" 2>/dev/null)" || url=""
    [ -n "$url" ] || die 1 "The setup page is not running. Karakos may be set up already." "setup-url"
    printf '%s\n' "$url"
}

cmd_password() {
    check_platform
    if [ ! -t 1 ]; then
        printf '%s\n' "Dashboard password is not printed because output is not a terminal." >&2
        exit 1
    fi
    require_installed "password"
    [ -f "${APP_DIR}/config/.env" ] || die 1 "Setup is not finished." "password"
    sed -n 's/^DASHBOARD_PASSWORD=//p' "${APP_DIR}/config/.env" | sed -n '$p' \
        | sed "s/^[\"']//; s/[\"']\$//"
}

cmd_logs() {
    check_platform
    require_installed "logs"
    local files
    files=("${APP_DIR}/logs/native"/*.log)
    if [ ! -e "${files[0]}" ]; then
        die 1 "There are no logs yet." "logs"
    fi
    if [ -t 1 ]; then
        tail -n 100 -f "${files[@]}"
    else
        tail -n 100 "${files[@]}"
    fi
}

cmd_upgrade() {
    local branch="$DEFAULT_BRANCH"
    while [ $# -gt 0 ]; do
        case "$1" in
            --branch)        branch="${2:?--branch needs a value}"; shift 2 ;;
            --branch=*)      branch="${1#--branch=}"; shift ;;
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for upgrade: $1" "args" ;;
        esac
    done
    tools_to_stderr
    check_platform
    require_installed "upgrade"
    setup_done || die 1 "Finish the setup first." "upgrade"
    emit "upgrade" "running" "Upgrading Karakos." 20
    KARAKOS_HOME="$APP_DIR" WORKSPACE_ROOT="$APP_DIR" KARAKOS_REF="$branch" \
        bash "${APP_DIR}/bin/native-upgrade.sh" \
        || die 1 "Could not upgrade Karakos." "upgrade"
    emit "upgrade" "done" "Karakos upgrade complete." 100
}

# Exits unless APP_DIR and STATE_DIR are safe to delete.
check_may_delete() {
    local app home state
    owns_app && [ ! -L "$APP_DIR" ] \
        || die 1 "This installer did not make the karakos folder, so nothing was deleted." "uninstall"
    app="$(real_path "$APP_DIR")"
    home="$(real_path "$HOME")"
    case "$app" in
        "$home"/?*) ;;
        *) die 1 "The karakos folder is not inside your home folder, so nothing was deleted." "uninstall" ;;
    esac
    state="$(real_path "$STATE_DIR")"
    case "${home}/" in
        "${state%/}"/*) die 1 "The state folder holds your home folder, so nothing was deleted." "uninstall" ;;
    esac
}

# Our own org.karakos plists. Another checkout's plists and jobs are not ours.
our_service_plists() {
    local plist other
    for plist in "${PLIST_DIR}"/org.karakos.*.plist; do
        [ -e "$plist" ] || continue
        other="$(plist_checkout "$plist")"
        [ -n "$other" ] || continue
        [ "$(real_path "$other")" != "$(real_path "$APP_DIR")" ] || printf '%s\n' "$plist"
    done
}

# True when a service job that is not another checkout's is still loaded.
service_loaded() {
    local label plist other
    for label in $SERVICE_LABELS; do
        plist="${PLIST_DIR}/${label}.plist"
        if [ -e "$plist" ]; then
            other="$(plist_checkout "$plist")"
            [ -z "$other" ] || [ "$(real_path "$other")" = "$(real_path "$APP_DIR")" ] || continue
        fi
        ! job_loaded "$label" || return 0
    done
    return 1
}

cmd_uninstall() {
    local yes=0 label
    local stuck="A part of Karakos is still running, so nothing was deleted. Try again."
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes|-y)        yes=1; shift ;;
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for uninstall: $1" "args" ;;
        esac
    done
    if [ "$yes" != 1 ]; then
        if [ ! -t 0 ]; then
            die 2 "Uninstall needs confirmation. Type 'karakos' interactively or pass --yes." "uninstall"
        fi
        printf 'This deletes Karakos with its settings, memory and conversations.\n'
        printf 'Type karakos to confirm: '
        local reply=""
        read -r reply || true
        if [ "$reply" != "karakos" ]; then
            printf 'Cancelled.\n'
            exit 0
        fi
    fi
    tools_to_stderr
    check_platform
    check_may_delete
    cd /

    emit "uninstall" "running" "Deleting Karakos." 20
    if [ -n "$(our_service_plists)" ]; then
        KARAKOS_HOME="$APP_DIR" WORKSPACE_ROOT="$APP_DIR" bash "${APP_DIR}/bin/native-service.sh" uninstall \
            || die 1 "$stuck" "uninstall"
    fi
    for label in "$SETUP_LABEL" "$ASK_LABEL"; do
        job_stop "$label" || die 1 "$stuck" "uninstall"
    done
    ! service_loaded || die 1 "$stuck" "uninstall"

    rm -f "$SETUP_PLIST"
    rm -rf "${APP_DIR:?}"
    rm -rf "${STATE_DIR:?}"
    rm -rf "${HOME:?}/.config/karakos-setup"
    emit "uninstall" "done" "Karakos has been removed." 100
}

main() {
    if [ $# -lt 1 ]; then
        usage >&2
        exit 2
    fi
    local verb="$1"
    shift
    case "$verb" in
        create)    cmd_create "$@" ;;
        start)     cmd_start "$@" ;;
        stop)      cmd_stop "$@" ;;
        status)    cmd_status "$@" ;;
        open)      cmd_open "$@" ;;
        url)       cmd_url "$@" ;;
        password)  cmd_password "$@" ;;
        setup-url) cmd_setup_url "$@" ;;
        logs)      cmd_logs "$@" ;;
        upgrade)   cmd_upgrade "$@" ;;
        uninstall) cmd_uninstall "$@" ;;
        -h|--help|help) usage; exit 0 ;;
        *) die 2 "Unknown command: ${verb}" "args" ;;
    esac
}

CURRENT_PERCENT=10
main "$@"
