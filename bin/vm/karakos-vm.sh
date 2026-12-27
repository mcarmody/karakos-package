#!/usr/bin/env bash
# Karakos Lima VM controller for macOS.
# Usage:
#   karakos-vm.sh create [--memory GiB] [--disk GiB] [--cpus N] [--lan]
#                        [--branch REF] [--cli | --gui] [--answers FILE]
#                        [--folder look:PATH | --folder change:PATH]...
#                        [--progress-json]
#   karakos-vm.sh start [--progress-json]
#   karakos-vm.sh stop [--progress-json]
#   karakos-vm.sh status [--json]
#   karakos-vm.sh open
#   karakos-vm.sh url
#   karakos-vm.sh password
#   karakos-vm.sh setup-url
#   karakos-vm.sh logs
#   karakos-vm.sh upgrade [--branch REF] [--progress-json]
#   karakos-vm.sh uninstall [--yes] [--progress-json]
#   karakos-vm.sh folders list [--json]
#   karakos-vm.sh folders check PATH [--with OTHER_PATH]...
#   karakos-vm.sh folders places PATH...
#   karakos-vm.sh folders add PATH [--level look|change]
#   karakos-vm.sh folders set ID --level look|change
#   karakos-vm.sh folders remove ID
#   karakos-vm.sh folders apply [--when-idle] [--progress-json]
#   karakos-vm.sh folders requests --json
#   karakos-vm.sh folders settle REQUEST_ID allowed FOLDER_ID [--later] | refused | failed
#   karakos-vm.sh folders stops [--progress-json]
#   karakos-vm.sh folders approve-address ADDRESS|none
#
# Exit codes:
#   0  done
#   2  usage error
#   3  needs a restart of the computer; "folders": the folder cannot be shared
#   4  not supported on this computer
#   5  download or checksum failure
#   7  a folder could not be added; Karakos runs without it
#   1  anything else
#
# Keep to bash 3.2 syntax (macOS ships bash 3.2).

set -euo pipefail

# Paths are bytes here: the same patterns and the same lengths in every language.
export LC_ALL=C

VM_NAME="karakos"
GUEST_USER="karakos"
GUEST_HOME="/home/${GUEST_USER}"
GUEST_CHECKOUT="${GUEST_HOME}/karakos"
LAUNCH_AGENT_LABEL="io.karakos.vm"

# Pinned Lima release for macOS (no Homebrew required).
# Source: https://github.com/lima-vm/lima/releases/tag/v2.3.1
# Asset SHA-256 digests fetched from the GitHub Releases API on 2026-12-24.
LIMA_VERSION="2.3.1"
LIMA_SHA256_ARM64="79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1"
LIMA_SHA256_X86_64="56a2c9f6a78267d333ebd48da3e254898dc5dce81eb16757e8908404de909baf"

# --lan: Lima's vzNAT gives an address that only this computer can reach, and its
# bridged mode needs socket_vmnet and an administrator password
# (https://lima-vm.io/docs/config/network/). Forwarding the dashboard port on
# every host address reaches the home network without either.

KARAKOS_REPO="${KARAKOS_REPO:-mcarmody/karakos-package}"
KARAKOS_REPO_URL="${KARAKOS_REPO_URL:-https://github.com/${KARAKOS_REPO}.git}"
DEFAULT_BRANCH="${KARAKOS_BRANCH:-main}"

APP_SUPPORT="${KARAKOS_APP_SUPPORT:-${HOME}/Library/Application Support/Karakos}"
LIMA_DIR="${APP_SUPPORT}/lima"
LAUNCH_AGENTS_DIR="${KARAKOS_LAUNCH_AGENTS_DIR:-${HOME}/Library/LaunchAgents}"
LAUNCH_AGENT_PLIST="${LAUNCH_AGENTS_DIR}/${LAUNCH_AGENT_LABEL}.plist"
SHORT_LIMA_HOME="${HOME}/.karakos-vm"
LONG_LIMA_HOME="${APP_SUPPORT}/vm"

# macOS Unix domain socket paths (sockaddr_un.sun_path) are limited to 104
# bytes (103 chars + NUL). Reserve 40 chars for "/<vm>/ssh.sock" and temp names.
LIMA_SOCKET_LIMIT=103
LIMA_SOCKET_RESERVE=40

# The folders of this computer that the virtual machine can open. The list is the
# computer's: nothing that the machine says can add a folder or raise a level.
SHARED_LIST="${APP_SUPPORT}/shared-folders.tsv"
# The list as the machine last ran with it, so that a failed change can be undone.
SHARED_APPLIED="${APP_SUPPORT}/shared-folders.applied.tsv"
LIST_LOCK="${APP_SUPPORT}/shared-folders.lock"
VM_LOCK="${APP_SUPPORT}/vm.lock"
# Answers to folder requests that the machine has not confirmed.
ANSWERS="${APP_SUPPORT}/folder-answers.tsv"
ANSWER_MAX_AGE=$((48 * 3600))
MACHINE_SECONDS="${KARAKOS_MACHINE_SECONDS:-15}"
MACHINE_MAX_BYTES=65536
NO_REQUESTS='{"requests":[],"stops":[]}'
# The app reads this line: an empty answer then says nothing about the requests.
NO_ANSWER="the virtual machine gave no answer about folder requests."
GUEST_SHARED="${GUEST_HOME}/shared"
MAX_FOLDERS=20
TAB=$'\t'
BLOCKED_SENTENCE="This folder cannot be shared. It holds macOS's or Karakos's own files. Choose a folder inside it instead."
ROLLBACK_SENTENCE="The folder could not be added. Karakos runs without it."
STOPPED_SENTENCE="The virtual machine did not start with this change, so it stays stopped."

PROGRESS_JSON=0

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT_PATH="${SCRIPT_DIR}/$(basename "$0")"

find_template() {
    if [ -n "${KARAKOS_LIMA_TEMPLATE:-}" ] && [ -f "$KARAKOS_LIMA_TEMPLATE" ]; then
        printf '%s\n' "$KARAKOS_LIMA_TEMPLATE"
        return 0
    fi
    if [ -f "${SCRIPT_DIR}/../../vm/lima/karakos.yaml" ]; then
        printf '%s\n' "${SCRIPT_DIR}/../../vm/lima/karakos.yaml"
        return 0
    fi
    if [ -f "${APP_SUPPORT}/vm-template/karakos.yaml" ]; then
        printf '%s\n' "${APP_SUPPORT}/vm-template/karakos.yaml"
        return 0
    fi
    return 1
}

resolve_lima_home() {
    if [ -n "${KARAKOS_LIMA_HOME:-}" ]; then
        printf '%s\n' "$KARAKOS_LIMA_HOME"
        return 0
    fi
    local max_len
    max_len=$((LIMA_SOCKET_LIMIT - LIMA_SOCKET_RESERVE))
    if [ "${#LONG_LIMA_HOME}" -le "$max_len" ]; then
        printf '%s\n' "$LONG_LIMA_HOME"
    else
        printf '%s\n' "$SHORT_LIMA_HOME"
    fi
}

LIMA_HOME="$(resolve_lima_home)"
export LIMA_HOME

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
        # "|| true": the app may be gone, and the change still has to finish.
        printf '{"step":"%s","status":"%s","text":"%s","percent":%s}\n' \
            "$(json_escape "$step")" \
            "$(json_escape "$status")" \
            "$(json_escape "$text")" \
            "$pct_json" || true
    else
        printf '%s\n' "$text" || true
    fi
}

warn() {
    printf 'Warning: %s\n' "$1" >&2 || true
}

die() {
    local code="$1" msg="$2" step="${3:-error}"
    if [ "$PROGRESS_JSON" = 1 ]; then
        emit "$step" "failed" "$msg" "null"
    fi
    printf 'Error: %s\n' "$msg" >&2 || true
    exit "$code"
}

usage() {
    sed -n '2,34p' "$0" | sed 's/^# \{0,1\}//'
}

check_platform() {
    local os ver major
    os="$(uname -s)"
    if [ "$os" != "Darwin" ]; then
        die 4 "This installer command is for macOS only (found ${os})." "platform"
    fi
    if ! command -v sw_vers >/dev/null 2>&1; then
        die 4 "Could not determine macOS version (sw_vers not found)." "platform"
    fi
    ver="$(sw_vers -productVersion)"
    major="${ver%%.*}"
    case "$major" in
        ''|*[!0-9]*)
            die 4 "Could not read macOS version (${ver})." "platform"
            ;;
    esac
    if [ "$major" -lt 13 ]; then
        die 4 "Karakos requires macOS 13 or later (this computer has macOS ${ver})." "platform"
    fi
}

lima_arch() {
    local m
    m="$(uname -m)"
    case "$m" in
        arm64|aarch64) printf '%s\n' "arm64" ;;
        x86_64|amd64)  printf '%s\n' "x86_64" ;;
        *) die 4 "Unsupported processor: ${m}." "platform" ;;
    esac
}

expected_lima_sha256() {
    local arch="$1"
    case "$arch" in
        arm64)  printf '%s\n' "$LIMA_SHA256_ARM64" ;;
        x86_64) printf '%s\n' "$LIMA_SHA256_X86_64" ;;
        *) die 4 "Unsupported processor: ${arch}." "platform" ;;
    esac
}

sha256_file() {
    local f="$1"
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$f" | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$f" | awk '{print $1}'
    else
        die 1 "Neither shasum nor sha256sum is available." "lima"
    fi
}

limactl_bin() {
    if [ -x "${LIMA_DIR}/bin/limactl" ]; then
        printf '%s\n' "${LIMA_DIR}/bin/limactl"
        return 0
    fi
    if command -v limactl >/dev/null 2>&1; then
        command -v limactl
        return 0
    fi
    return 1
}

ensure_lima() {
    if [ -x "${LIMA_DIR}/bin/limactl" ]; then
        return 0
    fi
    # Allow tests and pre-installed paths to provide limactl directly.
    if [ "${KARAKOS_USE_PATH_LIMACTL:-0}" = 1 ] && command -v limactl >/dev/null 2>&1; then
        return 0
    fi
    local arch expected url tmpdir archive actual
    arch="$(lima_arch)"
    expected="$(expected_lima_sha256 "$arch")"
    url="https://github.com/lima-vm/lima/releases/download/v${LIMA_VERSION}/lima-${LIMA_VERSION}-Darwin-${arch}.tar.gz"
    emit "lima" "running" "Downloading Lima ${LIMA_VERSION} for ${arch}." 10
    umask 077
    tmpdir="$(mktemp -d)"
    archive="${tmpdir}/lima.tar.gz"
    if ! curl -fsSL -o "$archive" "$url"; then
        rm -rf "$tmpdir"
        die 5 "Could not download Lima ${LIMA_VERSION}." "lima"
    fi
    actual="$(sha256_file "$archive")"
    if [ "$actual" != "$expected" ]; then
        rm -rf "$tmpdir"
        die 5 "Downloaded Lima archive failed the checksum check. Stopping for safety." "lima"
    fi
    mkdir -p "$LIMA_DIR"
    if ! tar -xzf "$archive" -C "$LIMA_DIR"; then
        rm -rf "$tmpdir"
        die 5 "Could not unpack the Lima archive." "lima"
    fi
    rm -rf "$tmpdir"
    if [ ! -x "${LIMA_DIR}/bin/limactl" ]; then
        die 5 "Lima archive did not contain bin/limactl." "lima"
    fi
    emit "lima" "done" "Installed Lima ${LIMA_VERSION}." 20
}

host_memory_gib() {
    local bytes kb
    if command -v sysctl >/dev/null 2>&1; then
        bytes="$(sysctl -n hw.memsize 2>/dev/null || true)"
        case "$bytes" in
            ''|*[!0-9]*) ;;
            *)
                printf '%s\n' $((bytes / 1073741824))
                return 0
                ;;
        esac
    fi
    if [ -r /proc/meminfo ]; then
        kb="$(awk '/^MemTotal:/ {print $2; exit}' /proc/meminfo 2>/dev/null || true)"
        case "$kb" in
            ''|*[!0-9]*) ;;
            *)
                printf '%s\n' $((kb / 1048576))
                return 0
                ;;
        esac
    fi
    printf '%s\n' 8
}

host_cpus() {
    local n
    if command -v sysctl >/dev/null 2>&1; then
        n="$(sysctl -n hw.ncpu 2>/dev/null || true)"
        case "$n" in
            ''|*[!0-9]*) ;;
            *) printf '%s\n' "$n"; return 0 ;;
        esac
    fi
    if command -v nproc >/dev/null 2>&1; then
        n="$(nproc 2>/dev/null || true)"
        case "$n" in
            ''|*[!0-9]*) ;;
            *) printf '%s\n' "$n"; return 0 ;;
        esac
    fi
    printf '%s\n' 2
}

host_disk_free_gib() {
    local target="$HOME"
    [ -d "$target" ] || target="/"
    local kb
    kb="$(df -k "$target" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
    case "$kb" in
        ''|*[!0-9]*) printf '%s\n' 0 ;;
        *) printf '%s\n' $((kb / 1048576)) ;;
    esac
}

default_memory_gib() {
    local host_mem="$1"
    local half
    half=$((host_mem / 2))
    local mem=4
    if [ "$half" -lt "$mem" ]; then
        mem="$half"
    fi
    if [ "$mem" -lt 3 ]; then
        mem=3
    fi
    printf '%s\n' "$mem"
}

validate_positive_int() {
    local name="$1" val="$2"
    case "$val" in
        ''|0|*[!0-9]*)
            die 2 "${name} must be a positive whole number (got '${val}')." "args"
            ;;
    esac
}

# Run a command in the guest. Without --workdir, limactl tries the caller's own
# directory first and prints an error, because nothing is mounted.
guest() {
    local bin
    bin="$(limactl_bin)" || return 1
    "$bin" shell --workdir / "$VM_NAME" -- "$@"
}

vm_lima_status() {
    local bin
    bin="$(limactl_bin)" || { printf '%s\n' "absent"; return 0; }
    local out
    out="$("$bin" list --format '{{.Name}} {{.Status}}' 2>/dev/null | awk -v n="$VM_NAME" '$1==n {print $2; exit}' || true)"
    if [ -z "$out" ]; then
        printf '%s\n' "absent"
    else
        printf '%s\n' "$out"
    fi
}

vm_exists() {
    [ "$(vm_lima_status)" != absent ]
}

install_launch_agent() {
    local target_script="$1"
    mkdir -p "$LAUNCH_AGENTS_DIR"
    cat > "$LAUNCH_AGENT_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LAUNCH_AGENT_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${target_script}</string>
    <string>start</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>LIMA_HOME</key>
    <string>${LIMA_HOME}</string>
  </dict>
</dict>
</plist>
EOF
    if command -v launchctl >/dev/null 2>&1; then
        launchctl load "$LAUNCH_AGENT_PLIST" >/dev/null 2>&1 || true
    fi
}

remove_launch_agent() {
    if [ -f "$LAUNCH_AGENT_PLIST" ]; then
        if command -v launchctl >/dev/null 2>&1; then
            launchctl unload "$LAUNCH_AGENT_PLIST" >/dev/null 2>&1 || true
        fi
        rm -f "$LAUNCH_AGENT_PLIST"
    fi
}

open_url_in_browser() {
    local url="$1"
    if command -v open >/dev/null 2>&1; then
        open "$url"
    elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$url"
    else
        printf 'Open this address in your browser: %s\n' "$url"
    fi
}

build_instance_config() {
    local src="$1" dst="$2" memory="$3" disk="$4" cpus="$5" lan="$6"
    # Rewrite resource lines while keeping the rest of the template intact.
    sed \
        -e "s/^cpus:.*/cpus: ${cpus}/" \
        -e "s/^memory:.*/memory: \"${memory}GiB\"/" \
        -e "s/^disk:.*/disk: \"${disk}GiB\"/" \
        "$src" > "$dst"
    if [ "$lan" = 1 ]; then
        # The dashboard only: the setup page never leaves this computer.
        awk '/guestPort:/ {dash = ($2 == 3000)}
             dash && /hostIP:/ {sub(/127\.0\.0\.1/, "0.0.0.0")} {print}' \
            "$dst" > "${dst}.lan"
        mv "${dst}.lan" "$dst"
    fi
}

# One flat JSON object of our own making (guest-status.sh). macOS has no python3
# or jq of its own: its python3 opens a dialog that offers the developer tools.
json_field() {
    printf '%s' "$1" | sed -n "s/.*\"$2\": *\"\{0,1\}\([^\",}]*\)\"\{0,1\}[,}].*/\1/p"
}

# The guest counts its own steps from 0 to 100. Fit them between two points of
# the whole installation, so that the bar never moves back.
scale_progress() {
    local lo="$1" hi="$2" line p
    while IFS= read -r line || [ -n "$line" ]; do
        if [[ "$line" =~ \"percent\":\ *([0-9]+) ]]; then
            p="${BASH_REMATCH[1]}"
            line="${line/${BASH_REMATCH[0]}/\"percent\":$((lo + p * (hi - lo) / 100))}"
        fi
        printf '%s\n' "$line"
    done
}

# ---------------------------------------------------------------------------
# Shared folders
# ---------------------------------------------------------------------------

HELD_LOCKS=""
NL=$'\n'

lock_owner() {
    # A process number comes round again after a restart; its start time does not.
    printf '%s %s' "$1" "$(ps -p "$1" -o lstart= 2>/dev/null || true)"
}

lock_owner_alive() {
    local pid="${1%% *}"
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    kill -0 "$pid" 2>/dev/null && [ "$(lock_owner "$pid")" = "$1" ]
}

# Two runs never work at the same time. mkdir is the lock; one whose process is
# gone is taken over.
lock_acquire() {
    local lock="$1" owner said=0 empty=0
    mkdir -p "$APP_SUPPORT"
    while ! mkdir "$lock" 2>/dev/null; do
        owner="$(cat "$lock/owner" 2>/dev/null || true)"
        if [ -z "$owner" ]; then empty=$((empty + 1)); else empty=0; fi
        # An owner not written yet gets a few seconds.
        if { [ -n "$owner" ] && ! lock_owner_alive "$owner"; } || [ "$empty" -ge 5 ]; then
            # One taker at a time, or each of two could remove the other's new lock.
            if mkdir "$lock.steal" 2>/dev/null; then
                if [ "$(cat "$lock/owner" 2>/dev/null || true)" = "$owner" ]; then
                    rm -rf "$lock"
                fi
                rmdir "$lock.steal" 2>/dev/null || true
                continue
            fi
            [ -z "$(find "$lock.steal" -prune -mmin +1 2>/dev/null || true)" ] \
                || rmdir "$lock.steal" 2>/dev/null || true
        fi
        if [ "$said" = 0 ] && [ "$lock" = "$VM_LOCK" ]; then
            said=1
            emit "lock" "running" "Waiting for another change to finish." >&2
        fi
        sleep 1
    done
    lock_owner "$$" > "$lock/owner"
    HELD_LOCKS="${HELD_LOCKS}${lock}${NL}"
    trap release_locks EXIT
}

lock_release() {
    rm -rf "$1"
    local gone="$1${NL}"
    HELD_LOCKS="${HELD_LOCKS//"$gone"/}"
}

release_locks() {
    local lock
    while IFS= read -r lock; do
        [ -z "$lock" ] || rm -rf "$lock"
    done <<< "$HELD_LOCKS"
    HELD_LOCKS=""
}

# The real path of a folder, in REAL. The "x" keeps a newline at the end of a
# name, which $(...) would cut off and so name another folder.
resolve_dir() {
    local out
    REAL=""
    out="$(CDPATH='' cd -P -- "$1" >/dev/null 2>&1 && pwd -P && printf x)" || return 1
    out="${out%x}"
    out="${out%$'\n'}"
    while [ "${out#//}" != "$out" ]; do out="${out#/}"; done
    REAL="$out"
}

# True when a path cannot be written into the configuration as it is: a control
# character, a line break of another alphabet, bytes that are no text, or "{{",
# which Lima reads as a template.
unsafe_text() {
    case "$1" in
        *'{{'*|*[[:cntrl:]]*) return 0 ;;
    esac
    if printf '%s' "$1" | grep -qE "$(printf '\302[\200-\237]|\342\200[\250\251]|\357\273\277|\357\277[\276\277]')"; then
        return 0
    fi
    if command -v iconv >/dev/null 2>&1; then
        printf '%s' "$1" | iconv -f UTF-8 -t UTF-8 >/dev/null 2>&1 || return 0
    fi
    return 1
}

# Device and inode, following links. The disk ignores upper and lower case and
# has more than one name for a place, so two paths are compared by these only.
STAT_FLAG=""
stat_style() {
    [ -z "$STAT_FLAG" ] || return 0
    if stat -c '%i' / >/dev/null 2>&1; then STAT_FLAG="-c"; else STAT_FLAG="-f"; fi
}

stat_ids() {
    stat -L "$STAT_FLAG" '%d:%i' -- "$@" 2>/dev/null
}

# CHAIN is the folder and each folder above it, up to "/".
set_chain() {
    local p="$1"
    CHAIN=("$p")
    while [ "$p" != "/" ]; do
        p="${p%/*}"
        [ -n "$p" ] || p="/"
        CHAIN[${#CHAIN[@]}]="$p"
    done
}

# CHAIN and, beside it, IDS. Fails when one of them cannot be looked at.
set_chain_ids() {
    local id out
    stat_style
    set_chain "$1"
    IDS=()
    out="$(stat_ids "${CHAIN[@]}")" || return 1
    while IFS= read -r id; do
        IDS[${#IDS[@]}]="$id"
    done <<< "$out"
    [ "${#IDS[@]}" = "${#CHAIN[@]}" ]
}

# HOLD_IDS: a folder with one of these is a protected place, or holds one.
# TREE_IDS: a folder with one of these above it (or itself) lies inside one.
PROTECTED_READY=0
load_protected() {
    [ "$PROTECTED_READY" = 0 ] || return 0
    stat_style
    local root="${KARAKOS_PROTECTED_ROOT:-}" p out n=0
    local REAL=""   # the caller's REAL holds the folder that is being checked
    local places=()
    for p in /System /Library /Applications /usr /bin /sbin /private /opt /dev /cores; do
        places[n]="$p"; n=$((n + 1))
        # The tests add a stand-in for places that Linux does not have. It only adds.
        if [ -n "$root" ]; then places[n]="${root}${p}"; n=$((n + 1)); fi
    done
    for p in "${HOME}/Library" "$APP_SUPPORT" "$LIMA_HOME" "$SHORT_LIMA_HOME" "$LONG_LIMA_HOME" \
             "$LAUNCH_AGENTS_DIR" "${HOME}/karakos" "${HOME}/.karakos-local"; do
        places[n]="$p"; n=$((n + 1))
    done
    # The app that runs this script: an agent that could change it would be outside.
    case "$SCRIPT_DIR" in
        *.app/Contents/Resources/bin/vm) places[n]="${SCRIPT_DIR%/Contents/Resources/bin/vm}"; n=$((n + 1)) ;;
    esac

    HOLD_IDS=" "
    TREE_IDS=" "
    local volumes="/Volumes"
    out="$(stat_ids / "$volumes" ${root:+"${root}${volumes}"} || true)"
    HOLD_IDS="${HOLD_IDS}${out//$'\n'/ } "

    local i=0
    while [ "$i" -lt "$n" ]; do
        p="${places[i]}"
        i=$((i + 1))
        protect_holders "$p"
        out="$(stat_ids "$p" || true)"
        [ -z "$out" ] || TREE_IDS="${TREE_IDS}${out} "
        if resolve_dir "$p"; then protect_holders "$REAL"; fi
    done
    protect_holders "$HOME"
    if resolve_dir "$HOME"; then protect_holders "$REAL"; fi

    HOME_ID="$(stat_ids "$HOME" || true)"
    LIBRARY_ID="$(stat_ids "${HOME}/Library" || true)"
    ICLOUD_ID="$(stat_ids "${HOME}/Library/Mobile Documents/com~apple~CloudDocs" || true)"
    CLOUDSTORAGE_ID="$(stat_ids "${HOME}/Library/CloudStorage" || true)"
    PROTECTED_READY=1
}

# A place that is not there yet still counts for the folders above it that are.
protect_holders() {
    local out
    case "$1" in /*) ;; *) return 0 ;; esac
    set_chain "$1"
    out="$(stat_ids "${CHAIN[@]}" || true)"
    HOLD_IDS="${HOLD_IDS}${out//$'\n'/ } "
}

# Whether the real folder $1 may be shared, as far as the place goes.
allowed_place() {
    local k n cloud=0 id home_at=-1
    load_protected
    set_chain_ids "$1" || return 1
    n="${#IDS[@]}"
    case "$HOLD_IDS" in *" ${IDS[0]} "*) return 1 ;; esac
    k=1
    while [ "$k" -lt "$n" ]; do
        # Strictly inside iCloud Drive, or two levels inside the other cloud folders.
        [ "${IDS[k]}" != "$ICLOUD_ID" ] || cloud=1
        if [ "$k" -ge 2 ] && [ "${IDS[k]}" = "$CLOUDSTORAGE_ID" ]; then cloud=1; fi
        k=$((k + 1))
    done
    k=0
    while [ "$k" -lt "$n" ]; do
        id="${IDS[k]}"
        case "$TREE_IDS" in
            *" $id "*)
                if [ "$id" != "$LIBRARY_ID" ] || [ "$cloud" = 0 ]; then return 1; fi
                ;;
        esac
        if [ "$home_at" = -1 ] && [ "$id" = "$HOME_ID" ]; then home_at="$k"; fi
        k=$((k + 1))
    done
    # A hidden folder of the home folder, or one inside one.
    k=0
    while [ "$k" -lt "$home_at" ]; do
        case "${CHAIN[k]##*/}" in .*) return 1 ;; esac
        k=$((k + 1))
    done
    return 0
}

# One folder, on its own. REAL holds its real path, or REASON one sentence.
check_folder() {
    local p="$1"
    REAL=""
    REASON=""
    case "$p" in
        /*) ;;
        *) REASON="A shared folder needs a full path that starts with /."; return 1 ;;
    esac
    if unsafe_text "$p"; then
        REASON="This folder cannot be shared. Its name has characters that the virtual machine cannot take."
        return 1
    fi
    if [ ! -d "$p" ]; then
        REASON="There is no folder at this place."
        return 1
    fi
    if ! resolve_dir "$p" || [ ! -r "$REAL" ] || [ ! -x "$REAL" ]; then
        REASON="This account cannot open the folder."
        return 1
    fi
    if unsafe_text "$REAL"; then
        REASON="This folder cannot be shared. Its name has characters that the virtual machine cannot take."
        return 1
    fi
    local real="$REAL"
    if ! allowed_place "$real"; then
        REAL=""
        REASON="$BLOCKED_SENTENCE"
        return 1
    fi
    return 0
}

lower_text() {
    printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

# Whether two real paths are the same folder.
same_folder() {
    local a b
    [ "$1" != "$2" ] || return 0
    stat_style
    a="$(stat_ids "$1")" || return 1
    b="$(stat_ids "$2")" || return 1
    [ "$a" = "$b" ]
}

# Whether the real folder $1 is the same as, inside, or around the listed path $2.
folders_overlap() {
    local a="$1" b="$2" la lb ids_a id_a
    [ "$a" != "$b" ] || return 0
    # A listed folder that is gone, or is a link now, is compared by its text.
    if [ ! -d "$b" ] || ! resolve_dir "$b" || [ "$REAL" != "$b" ]; then
        la="$(lower_text "$a")"
        lb="$(lower_text "$b")"
        case "$la/" in "$lb/"*) return 0 ;; esac
        case "$lb/" in "$la/"*) return 0 ;; esac
        return 1
    fi
    set_chain_ids "$a" || return 0
    id_a="${IDS[0]}"
    ids_a=" ${IDS[*]} "
    set_chain_ids "$b" || return 0
    case "$ids_a" in *" ${IDS[0]} "*) return 0 ;; esac
    case " ${IDS[*]} " in *" $id_a "*) return 0 ;; esac
    return 1
}

# The list in F_ID, F_LEVEL, F_MOUNT, F_SINCE and F_PATH (F_N lines), from the
# text of a list file. A line that is not wholly right shares nothing.
parse_list() {
    local id level mount since path
    F_N=0
    F_ID=() F_LEVEL=() F_MOUNT=() F_SINCE=() F_PATH=()
    while IFS="$TAB" read -r id level mount since path || [ -n "$id" ]; do
        case "$id" in ????????) ;; *) continue ;; esac
        case "$id" in *[!0-9a-f]*) continue ;; esac
        case "$level" in look|change) ;; *) continue ;; esac
        case "$mount" in ''|.*|*[!A-Za-z0-9._-]*) continue ;; esac
        case "$since" in ????-??-??) ;; *) continue ;; esac
        case "$path" in /*) ;; *) continue ;; esac
        ! unsafe_text "$path" || continue
        F_ID[F_N]="$id"
        F_LEVEL[F_N]="$level"
        F_MOUNT[F_N]="$mount"
        F_SINCE[F_N]="$since"
        F_PATH[F_N]="$path"
        F_N=$((F_N + 1))
        [ "$F_N" -lt "$MAX_FOLDERS" ] || break
    done <<< "$1"
}

read_file() {
    cat "$1" 2>/dev/null || true
}

load_list() {
    parse_list "$(read_file "${1:-$SHARED_LIST}")"
}

# Write F_* to a list file, readable by this account only.
save_list() {
    local file="${1:-$SHARED_LIST}" tmp i=0
    mkdir -p "$APP_SUPPORT"
    tmp="${file}.new.$$"
    (
        umask 077
        : > "$tmp"
        while [ "$i" -lt "$F_N" ]; do
            printf '%s\t%s\t%s\t%s\t%s\n' "${F_ID[i]}" "${F_LEVEL[i]}" "${F_MOUNT[i]}" "${F_SINCE[i]}" "${F_PATH[i]}" >> "$tmp"
            i=$((i + 1))
        done
    )
    chmod 0600 "$tmp"
    mv -f "$tmp" "$file"
}

# Remove the entry $2 from the list file $1, or set its level to $3.
rewrite_list() {
    local file="$1" id="$2" level="${3:-}" i=0 n=0
    [ -f "$file" ] || return 0
    load_list "$file"
    while [ "$i" -lt "$F_N" ]; do
        if [ "${F_ID[i]}" != "$id" ] || [ -n "$level" ]; then
            F_ID[n]="${F_ID[i]}"
            F_MOUNT[n]="${F_MOUNT[i]}"
            F_SINCE[n]="${F_SINCE[i]}"
            F_PATH[n]="${F_PATH[i]}"
            if [ "${F_ID[i]}" = "$id" ]; then F_LEVEL[n]="$level"; else F_LEVEL[n]="${F_LEVEL[i]}"; fi
            n=$((n + 1))
        fi
        i=$((i + 1))
    done
    F_N="$n"
    save_list "$file"
}

list_index() {
    local i=0
    while [ "$i" -lt "$F_N" ]; do
        if [ "${F_ID[i]}" = "$1" ]; then printf '%s\n' "$i"; return 0; fi
        i=$((i + 1))
    done
    return 1
}

# Whether $1 may join the list that is loaded, and the other real folders after
# it. REAL holds its real path, or REASON one sentence.
check_addition() {
    local p="$1" i=0 real other
    shift
    check_folder "$p" || return 1
    real="$REAL"
    while [ "$i" -lt "$F_N" ]; do
        if folders_overlap "$real" "${F_PATH[i]}"; then
            REASON="This folder overlaps ${F_PATH[i]##*/}, which is shared already."
            return 1
        fi
        i=$((i + 1))
    done
    for other in "$@"; do
        if folders_overlap "$real" "$other"; then
            REASON="This folder overlaps ${other##*/}, which is shared already."
            return 1
        fi
    done
    if [ $((F_N + $#)) -ge "$MAX_FOLDERS" ]; then
        REASON="Karakos can share at most ${MAX_FOLDERS} folders."
        return 1
    fi
    REAL="$real"
}

# The name of the folder in the machine: the last part of the path, made plain.
mount_name() {
    local base="${1##*/}" name try n=2 i
    # One "-" for each character, so the later bytes of one go first.
    name="$(printf '%s' "$base" | tr -d '\200-\277' | tr -c 'A-Za-z0-9._-' '-')"
    while [ "${name#.}" != "$name" ]; do name="${name#.}"; done
    [ -n "$name" ] || name="folder"
    name="${name:0:200}"
    try="$name"
    while :; do
        i=0
        while [ "$i" -lt "$F_N" ] && [ "${F_MOUNT[i]}" != "$try" ]; do i=$((i + 1)); done
        [ "$i" -lt "$F_N" ] || break
        try="${name}-${n}"
        n=$((n + 1))
    done
    printf '%s\n' "$try"
}

new_folder_id() {
    local id
    while :; do
        id="$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
        case "$id" in ????????) list_index "$id" >/dev/null || break ;; esac
    done
    printf '%s\n' "$id"
}

# Append the checked real folder $1 to the loaded list. Its id is in NEW_ID.
append_folder() {
    local mount
    NEW_ID="$(new_folder_id)"
    mount="$(mount_name "$1")"
    F_ID[F_N]="$NEW_ID"
    F_LEVEL[F_N]="$2"
    F_MOUNT[F_N]="$mount"
    F_SINCE[F_N]="$(date +%Y-%m-%d)"
    F_PATH[F_N]="$1"
    F_N=$((F_N + 1))
}

# Whether the listed folder is still there, the same, and may still be shared.
entry_usable() {
    check_folder "$1" && [ "$REAL" = "$1" ]
}

# --- The plan: what the machine should mount, as P_* (P_N lines) -------------

P_N=0
LIST_TEXT=""

build_plan() {
    local i=0 j real usable
    LIST_TEXT="$(read_file "$SHARED_LIST")"
    parse_list "$LIST_TEXT"
    P_N=0
    P_ID=() P_LEVEL=() P_MOUNT=() P_SINCE=() P_PATH=()
    while [ "$i" -lt "$F_N" ]; do
        real="${F_PATH[i]}"
        usable=0
        if entry_usable "$real"; then
            usable=1
            j=0
            while [ "$j" -lt "$P_N" ]; do
                if folders_overlap "$real" "${P_PATH[j]}"; then usable=0; break; fi
                j=$((j + 1))
            done
        fi
        if [ "$usable" = 0 ]; then
            warn "${real##*/} is not shared this time: it is not found, or may no longer be shared."
        else
            P_ID[P_N]="${F_ID[i]}"
            P_LEVEL[P_N]="${F_LEVEL[i]}"
            P_MOUNT[P_N]="${F_MOUNT[i]}"
            P_SINCE[P_N]="${F_SINCE[i]}"
            P_PATH[P_N]="$real"
            P_N=$((P_N + 1))
        fi
        i=$((i + 1))
    done
}

# --- The instance's configuration --------------------------------------------
#
# The mounts: block of the instance's lima.yaml is written here, not by
# "limactl edit". In Lima 2.3.1 that command changes a stopped instance without
# an editor in two ways only, and neither takes these values as they are:
#   --mount / --mount-only name no mount point of our choice, and read a ":w" at
#     the end of the path ("writable := strings.HasSuffix(s, \":w\")",
#     cmd/limactl/editflags/editflags.go);
#   --set takes a yq expression with the values written into it, because
#     "yqlib.ConfiguredSecurityPreferences.DisableEnvOps = true"
#     (pkg/yqutil/yqutil.go). https://lima-vm.io/docs/reference/limactl_edit/
# The new file is checked with "limactl validate" ("Validate YAML templates",
# https://lima-vm.io/docs/reference/limactl_validate/) before it takes the old
# one's place. In single quotes YAML reads every character as itself; only the
# quote is doubled. https://yaml.org/spec/1.2.2/#732-single-quoted-style

# The file for a machine that is not made yet.
NEW_CONFIG=""

config_file() {
    local f="${LIMA_HOME}/${VM_NAME}/lima.yaml"
    if [ ! -f "$f" ] && [ -n "$NEW_CONFIG" ]; then f="$NEW_CONFIG"; fi
    printf '%s\n' "$f"
}

yaml_quote() {
    local s="$1" q="'"
    printf "'%s'" "${s//$q/$q$q}"
}

mounts_block() {
    local i=0 writable
    if [ "$P_N" = 0 ]; then
        printf 'mounts: []\n'
        return 0
    fi
    printf 'mounts:\n'
    while [ "$i" -lt "$P_N" ]; do
        writable=false
        [ "${P_LEVEL[i]}" != change ] || writable=true
        printf -- '- location: %s\n' "$(yaml_quote "${P_PATH[i]}")"
        printf '  mountPoint: %s\n' "$(yaml_quote "${GUEST_SHARED}/${P_MOUNT[i]}")"
        printf '  writable: %s\n' "$writable"
        i=$((i + 1))
    done
}

# The mounts of a configuration, one line each: writable, mount point, location.
# Anything that this does not understand gives a line that matches nothing, so
# that the block is written again.
config_mounts() {
    [ -f "$1" ] || return 0
    awk '
        function value(v) {
            if (v ~ /^\047.*\047$/) { v = substr(v, 2, length(v) - 2); gsub(/\047\047/, "\047", v); return v }
            if (v ~ /^".*"$/) { if (index(v, "\\")) return "?"; return substr(v, 2, length(v) - 2) }
            sub(/[ \t]+#.*$/, "", v); sub(/[ \t]+$/, "", v); return v
        }
        function flush() {
            if (have) printf "%s\t%s\t%s\n", (writable == "true" ? "true" : "false"), point, location
            have = 0; writable = ""; point = ""; location = ""
        }
        /^mounts:/ {
            rest = $0; sub(/^mounts:[ \t]*/, "", rest)
            if (rest != "" && rest != "[]" && rest !~ /^#/) print "?"
            inside = 1; itemat = -1; next
        }
        inside && /^[^ \t#-]/ { flush(); inside = 0 }
        !inside || /^[ \t]*(#.*)?$/ { next }
        {
            match($0, /^[ \t]*/); indent = RLENGTH; body = substr($0, indent + 1)
            if (body ~ /^- / && (itemat < 0 || indent == itemat)) {
                flush(); itemat = indent; have = 1; body = substr(body, 3)
            } else if (indent != itemat + 2) next
            colon = index(body, ": ")
            if (!colon) next
            key = substr(body, 1, colon - 1); v = substr(body, colon + 2); sub(/^[ \t]+/, "", v)
            if (key == "location") location = value(v)
            else if (key == "mountPoint") point = value(v)
            else if (key == "writable") writable = value(v)
        }
        END { flush() }
    ' "$1"
}

plan_mounts() {
    local i=0 writable
    while [ "$i" -lt "$P_N" ]; do
        writable=false
        [ "${P_LEVEL[i]}" != change ] || writable=true
        printf '%s\t%s\t%s\n' "$writable" "${GUEST_SHARED}/${P_MOUNT[i]}" "${P_PATH[i]}"
        i=$((i + 1))
    done
}

# Whether the plan and the mounts in the configuration differ.
config_differs() {
    [ "$(config_mounts "$(config_file)" | sort)" != "$(plan_mounts | sort)" ]
}

write_mounts() {
    local target candidate bin block
    target="$(config_file)"
    [ -f "$target" ] || { warn "The virtual machine has no configuration."; return 1; }
    bin="$(limactl_bin)" || return 1
    block="$(mounts_block)"
    mkdir -p "${APP_SUPPORT}/vm-template"
    candidate="${APP_SUPPORT}/vm-template/candidate.yaml"
    KARAKOS_BLOCK="$block" awk '
        /^mounts:/ { print ENVIRON["KARAKOS_BLOCK"]; written = 1; skip = 1; next }
        skip && /^(#.*)?$/ { print; next }
        skip && /^([ \t]|-([ \t]|$)|\])/ { next }
        { skip = 0; print }
        END { if (!written) print ENVIRON["KARAKOS_BLOCK"] }
    ' "$target" > "$candidate" || return 1
    if ! "$bin" validate "$candidate" >&2; then
        rm -f "$candidate"
        warn "Lima did not accept the new configuration."
        return 1
    fi
    mv -f "$candidate" "$target" || return 1
    ! config_differs
}

# --- Bringing the machine up with the plan -----------------------------------

# "create" leaves the services to the bootstrap, which also repairs them.
START_SERVICES=1
# "folders apply" leaves the machine stopped when a change to less access fails.
STOP_ON_FAIL=0

guest_services() {
    [ "$START_SERVICES" = 1 ] || return 0
    lima_run guest bash -c "[ ! -f '${GUEST_CHECKOUT}/config/.env' ] || systemctl --user start karakos.target"
}

# "folders apply" keeps what Lima says in a file: the app may be closed meanwhile,
# and the restart still has to finish.
LIMA_LOG=""

lima_run() {
    if [ -n "$LIMA_LOG" ]; then "$@" >> "$LIMA_LOG" 2>&1; else "$@" >&2; fi
}

start_machine() {
    local bin
    bin="$(limactl_bin)" || return 1
    if [ -n "$NEW_CONFIG" ] && ! vm_exists; then
        lima_run "$bin" start --name="$VM_NAME" --tty=false "$NEW_CONFIG"
    else
        lima_run "$bin" start --tty=false "$VM_NAME"
    fi
}

stop_now() {
    local bin
    bin="$(limactl_bin)" || return 1
    lima_run "$bin" stop -f "$VM_NAME" || true
}

# Runs in the machine as the karakos user. "look" must refuse a new file: the
# level is the mount's, whatever the agents think.
GUEST_PROBE='d="$1"
if ! mountpoint -q "$d" || ! ls -A "$d" >/dev/null 2>&1; then echo unlistable; exit 0; fi
if [ "$2" = look ]; then
    t="$d/.karakos-write-test-$$-$RANDOM$RANDOM$RANDOM"
    if [ ! -e "$t" ] && touch "$t" 2>/dev/null; then rm -f "$t"; echo writable; exit 0; fi
fi
echo ok'

# Fills BAD_WRITE and UNLISTED with ids.
verify_plan() {
    local i=0 answer
    BAD_WRITE=""
    UNLISTED=""
    while [ "$i" -lt "$P_N" ]; do
        answer="$(guest bash -c "$GUEST_PROBE" probe "${GUEST_SHARED}/${P_MOUNT[i]}" "${P_LEVEL[i]}" </dev/null 2>/dev/null || true)"
        case "${answer##*$'\n'}" in
            ok) ;;
            writable)
                stop_now   # at once: the agents have more than they were given
                BAD_WRITE="${P_ID[i]}"
                return 0
                ;;
            *) UNLISTED="${UNLISTED} ${P_ID[i]}" ;;
        esac
        i=$((i + 1))
    done
}

# PENDING_ADD and PENDING_RAISE: what the machine has not run with yet.
find_pending() {
    local i=0 at
    PENDING_ADD=""
    PENDING_RAISE=""
    load_list "$SHARED_APPLIED"
    while [ "$i" -lt "$P_N" ]; do
        if ! at="$(list_index "${P_ID[i]}")"; then
            PENDING_ADD="${PENDING_ADD} ${P_ID[i]}"
        elif [ "${F_LEVEL[at]}" = look ] && [ "${P_LEVEL[i]}" = change ]; then
            PENDING_RAISE="${PENDING_RAISE} ${P_ID[i]}"
        fi
        i=$((i + 1))
    done
}

plan_name() {
    local i=0
    while [ "$i" -lt "$P_N" ]; do
        if [ "${P_ID[i]}" = "$1" ]; then printf '%s\n' "${P_PATH[i]##*/}"; return 0; fi
        i=$((i + 1))
    done
}

save_applied() {
    parse_list "$LIST_TEXT"
    save_list "$SHARED_APPLIED"
}

# Tell the machine what it has: names only, no path of this computer.
write_folders_info() {
    local computer json i=0 sep="" above
    computer="$(scutil --get ComputerName 2>/dev/null || true)"
    [ -n "$computer" ] || computer="Mac"
    json="{\"kind\":\"vm\",\"computer\":\"$(json_escape "$computer")\",\"folders\":["
    while [ "$i" -lt "$P_N" ]; do
        above="${P_PATH[i]%/*}"
        above="${above##*/}"
        json="${json}${sep}{\"name\":\"$(json_escape "${P_PATH[i]##*/}")\",\"mount\":\"${P_MOUNT[i]}\",\"level\":\"${P_LEVEL[i]}\",\"under\":\"$(json_escape "$above")\",\"since\":\"${P_SINCE[i]}\"}"
        sep=","
        i=$((i + 1))
    done
    json="${json}]}"
    guest bash -c 'umask 077; cd "$1" && mkdir -p data && cat > data/shared-folders.json.new && mv data/shared-folders.json.new data/shared-folders.json' \
        info "$GUEST_CHECKOUT" <<< "$json" >&2 \
        || warn "Karakos could not tell the virtual machine about the shared folders."
}

# Start the machine with the plan and check what it got. A running machine is
# only checked: its mounts change at a start.
#   0  it runs with the plan
#   7  a folder could not be added: it runs as before, and the list says so
#   1  it did not start; FAIL_TEXT says why
bring_up() {
    local status changed=0 failed="" id
    FAIL_TEXT=""
    BAD_WRITE=""
    UNLISTED=""
    status="$(vm_lima_status)"
    if [ "$status" = Running ] && config_differs; then
        # The list has changes that need a restart. They stay pending.
        guest_services || { FAIL_TEXT="The virtual machine runs, but Karakos did not start in it."; return 1; }
        return 0
    fi
    find_pending
    if config_differs; then
        changed=1
        write_mounts || failed="config"
    fi
    if [ -z "$failed" ]; then start_machine || failed="start"; fi
    if [ -z "$failed" ]; then guest_services || failed="services"; fi
    if [ -z "$failed" ]; then
        verify_plan
        [ -z "$BAD_WRITE" ] || failed="write"
        for id in $UNLISTED; do
            emit "check" "running" "$(plan_name "$id") cannot be listed in the virtual machine."
            case "$PENDING_ADD$PENDING_RAISE " in *" $id "*) failed="${failed:-list}" ;; esac
        done
    fi
    if [ -z "$failed" ]; then
        save_applied
        return 0
    fi

    case "$failed" in
        services) FAIL_TEXT="The virtual machine runs, but Karakos did not start in it." ;;
        *) FAIL_TEXT="Could not start the Karakos virtual machine." ;;
    esac
    # A machine that Lima did not even make says nothing about the folders.
    if [ -n "$NEW_CONFIG" ] && ! vm_exists; then return 1; fi
    # Nothing is new and nothing was taken away: there is nothing to undo.
    if [ -z "$PENDING_ADD$PENDING_RAISE$BAD_WRITE" ] && { [ "$changed" = 0 ] || [ "$STOP_ON_FAIL" = 0 ]; }; then
        return 1
    fi

    [ "$(vm_lima_status)" = Stopped ] || stop_now
    lock_acquire "$LIST_LOCK"
    for id in $BAD_WRITE; do
        warn "$(plan_name "$id") accepted a new file although it is shared to look only. It is no longer shared."
        rewrite_list "$SHARED_LIST" "$id"
        rewrite_list "$SHARED_APPLIED" "$id"
    done
    # Undo what was to give more. What was to give less stays.
    for id in $PENDING_ADD; do rewrite_list "$SHARED_LIST" "$id"; done
    for id in $PENDING_RAISE; do rewrite_list "$SHARED_LIST" "$id" look; done
    lock_release "$LIST_LOCK"

    if [ -z "$PENDING_ADD$PENDING_RAISE" ]; then
        if [ -n "$BAD_WRITE" ]; then
            FAIL_TEXT="A folder that is shared to look only accepted a change. It is no longer shared, and the virtual machine is stopped."
        else
            FAIL_TEXT="$STOPPED_SENTENCE"
        fi
        return 1
    fi

    build_plan
    if config_differs && ! write_mounts; then FAIL_TEXT="$STOPPED_SENTENCE"; return 1; fi
    if ! start_machine || ! guest_services; then
        stop_now
        FAIL_TEXT="$STOPPED_SENTENCE"
        return 1
    fi
    verify_plan
    if [ -n "$BAD_WRITE" ]; then
        stop_now
        FAIL_TEXT="$STOPPED_SENTENCE"
        return 1
    fi
    save_applied
    return 7
}

# The login item runs the copy in the app folder: keep it as new as this one.
refresh_installed_script() {
    local installed="${APP_SUPPORT}/bin/karakos-vm.sh"
    if [ -f "$installed" ] && [ "$SCRIPT_PATH" != "$installed" ] && ! cmp -s "$SCRIPT_PATH" "$installed"; then
        cp "$SCRIPT_PATH" "${installed}.new" && chmod 0755 "${installed}.new" && mv -f "${installed}.new" "$installed"
    fi
}

# --- Waiting for the agents ---------------------------------------------------

agent_busy() {
    local out
    [ "$(vm_lima_status)" = Running ] || return 1
    # Anything but a clear "a turn is running" counts as idle.
    out="$(guest bash -c 'f="$1/bin/vm/guest-idle.sh"; rc=2; if [ -f "$f" ]; then bash "$f" >/dev/null 2>&1; rc=$?; fi; echo "idle=$rc"' \
        idle "$GUEST_CHECKOUT" </dev/null 2>/dev/null || true)"
    [ "${out##*$'\n'}" = "idle=1" ]
}

# SIGUSR1 sets SKIP_WAIT.
SKIP_WAIT=0
wait_until_idle() {
    local said=0 pid
    while [ "$SKIP_WAIT" = 0 ] && agent_busy; do
        if [ "$said" = 0 ]; then
            said=1
            emit "idle" "running" "Waiting until the current work is finished."
        fi
        sleep "${KARAKOS_IDLE_POLL:-5}" &
        pid=$!
        wait "$pid" 2>/dev/null || true
        kill "$pid" 2>/dev/null || true
    done
    if [ "$SKIP_WAIT" = 1 ]; then
        emit "idle" "done" "Did not wait for the current work"
    else
        emit "idle" "done" "Karakos finished what it was doing"
    fi
}

# --- The verbs ----------------------------------------------------------------

# Whether the configuration $2 has the mount of the loaded folder $1.
mounted_as_listed() {
    local writable=false line
    [ "${F_LEVEL[$1]}" != change ] || writable=true
    line="${writable}${TAB}${GUEST_SHARED}/${F_MOUNT[$1]}${TAB}${F_PATH[$1]}"
    case $'\n'"$2"$'\n' in
        *$'\n'"$line"$'\n'*) return 0 ;;
    esac
    return 1
}

folders_list() {
    local as_json=0 i=0 state sep="" config="" made=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --json) as_json=1; shift ;;
            *) die 2 "Unknown option for folders list: $1" "args" ;;
        esac
    done
    if [ -f "$(config_file)" ]; then
        made=1
        config="$(config_mounts "$(config_file)")"
    fi
    load_list
    [ "$as_json" = 0 ] || printf '['
    while [ "$i" -lt "$F_N" ]; do
        state="ok"
        if ! entry_usable "${F_PATH[i]}"; then
            state="missing"
        elif [ "$made" = 1 ] && ! mounted_as_listed "$i" "$config"; then
            state="pending"
        fi
        if [ "$as_json" = 1 ]; then
            printf '%s{"id":"%s","level":"%s","name":"%s","path":"%s","mount":"%s","since":"%s","state":"%s"}' \
                "$sep" "${F_ID[i]}" "${F_LEVEL[i]}" "$(json_escape "${F_PATH[i]##*/}")" \
                "$(json_escape "${F_PATH[i]}")" "${F_MOUNT[i]}" "${F_SINCE[i]}" "$state"
            sep=","
        else
            printf '%s  %-6s  %-7s  %s\n' "${F_ID[i]}" "${F_LEVEL[i]}" "$state" "${F_PATH[i]}"
        fi
        i=$((i + 1))
    done
    [ "$as_json" = 0 ] || printf ']\n'
}

folders_check() {
    local path="" others=() n=0 i=0
    [ $# -ge 1 ] || die 2 "folders check needs a path." "args"
    path="$1"
    shift
    while [ $# -gt 0 ]; do
        case "$1" in
            --with)
                [ $# -ge 2 ] || die 2 "--with needs a path." "args"
                # A folder that was chosen and is not in the list yet.
                if resolve_dir "$2"; then others[n]="$REAL"; n=$((n + 1)); fi
                shift 2
                ;;
            *) die 2 "Unknown option for folders check: $1" "args" ;;
        esac
    done
    load_list
    if ! check_addition "$path" ${others[@]+"${others[@]}"}; then
        printf '%s\n' "$REASON" >&2
        exit 3
    fi
}

# Which of these folders may be shared as far as their place goes: one line, 1
# or 0, for each. For the list that the approval page shows.
folders_places() {
    local path
    for path in "$@"; do
        if check_folder "$path"; then echo 1; else echo 0; fi
    done
}

folders_add() {
    local path="" level="look"
    while [ $# -gt 0 ]; do
        case "$1" in
            --level)   level="${2:-}"; shift; [ $# -eq 0 ] || shift ;;
            --level=*) level="${1#--level=}"; shift ;;
            *) [ -z "$path" ] || die 2 "Unknown option for folders add: $1" "args"; path="$1"; shift ;;
        esac
    done
    [ -n "$path" ] || die 2 "folders add needs a path." "args"
    case "$level" in look|change) ;; *) die 2 "The level is look or change." "args" ;; esac
    lock_acquire "$LIST_LOCK"
    load_list
    if ! check_addition "$path"; then
        printf '%s\n' "$REASON" >&2
        exit 3
    fi
    append_folder "$REAL" "$level"
    save_list
    lock_release "$LIST_LOCK"
    printf '%s\n' "$NEW_ID"
}

folders_set() {
    local id="" level=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --level)   level="${2:-}"; shift; [ $# -eq 0 ] || shift ;;
            --level=*) level="${1#--level=}"; shift ;;
            *) [ -z "$id" ] || die 2 "Unknown option for folders set: $1" "args"; id="$1"; shift ;;
        esac
    done
    case "$level" in look|change) ;; *) die 2 "The level is look or change." "args" ;; esac
    lock_acquire "$LIST_LOCK"
    load_list
    list_index "$id" >/dev/null || die 1 "There is no shared folder with this id." "folders"
    rewrite_list "$SHARED_LIST" "$id" "$level"
    # A lower level counts at once: raising it again is a new change.
    [ "$level" != look ] || rewrite_list "$SHARED_APPLIED" "$id" look
    lock_release "$LIST_LOCK"
}

folders_remove() {
    [ $# -eq 1 ] || die 2 "folders remove needs one id." "args"
    lock_acquire "$LIST_LOCK"
    load_list
    list_index "$1" >/dev/null || die 1 "There is no shared folder with this id." "folders"
    rewrite_list "$SHARED_LIST" "$1"
    rewrite_list "$SHARED_APPLIED" "$1"
    lock_release "$LIST_LOCK"
}

folders_apply() {
    local when_idle=0 rc=0 bin status
    # Before anything: without this, "Restart now" would end the script.
    trap 'SKIP_WAIT=1' USR1
    trap '' PIPE
    while [ $# -gt 0 ]; do
        case "$1" in
            --when-idle)     when_idle=1; shift ;;
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for folders apply: $1" "args" ;;
        esac
    done
    check_platform
    bin="$(limactl_bin)" || die 1 "Lima is not installed. Run create first." "folders"
    if ! vm_exists; then
        emit "folders" "done" "There is no virtual machine yet. The list is used when it is made." 100
        return 0
    fi
    lock_acquire "$VM_LOCK"
    LIMA_LOG="${APP_SUPPORT}/folders.log"
    : > "$LIMA_LOG"
    STOP_ON_FAIL=1
    refresh_installed_script
    build_plan
    if ! config_differs; then
        # A run that was cut off may have left a start unchecked.
        if [ "$(vm_lima_status)" != Running ] || [ "$LIST_TEXT" = "$(read_file "$SHARED_APPLIED")" ]; then
            emit "folders" "done" "Nothing to change." 100
            return 0
        fi
    else
        [ "$when_idle" = 0 ] || wait_until_idle
        build_plan   # the list may have changed during the wait
        if ! config_differs; then
            emit "folders" "done" "Nothing to change." 100
            return 0
        fi
        emit "restart" "running" "Restarting the virtual machine"
        status="$(vm_lima_status)"
        if [ "$status" != Stopped ]; then
            lima_run "$bin" stop "$VM_NAME" || lima_run "$bin" stop -f "$VM_NAME" \
                || die 1 "Could not stop the Karakos virtual machine." "restart"
        fi
    fi
    bring_up || rc=$?
    [ "$rc" = 0 ] || tail -n 20 "$LIMA_LOG" >&2 || true
    case "$rc" in
        0)
            write_folders_info
            emit "restart" "done" "The virtual machine restarted"
            emit "folders" "done" "The shared folders are up to date." 100
            ;;
        7)
            write_folders_info
            die 7 "$ROLLBACK_SENTENCE" "folders"
            ;;
        *) die 1 "$FAIL_TEXT" "folders" ;;
    esac
}

# --- Folder requests ----------------------------------------------------------
#
# An agent in the machine asks for a folder; the person answers in the app.
# Everything that comes from the machine is untrusted: it is shown as text by
# the app, or names a request id that is checked here. It never becomes a path,
# an option, a mount name or a level.

# Like timeout(1), which macOS does not have. (bin/lib/timeout.sh falls back to
# python3, which macOS does not have either, and is not installed beside this
# script.) The command and what it started are a group of their own and are
# ended together. Exit 124 when the time is over. Its output must not be a pipe
# that the caller reads.
run_bounded() {
    local ticks=$(($1 * 5)) job rc=0
    shift
    set -m
    "$@" &
    job=$!
    set +m
    while kill -0 "$job" 2>/dev/null; do
        if [ "$ticks" -le 0 ]; then
            kill -TERM -- "-$job" 2>/dev/null || true
            sleep 1
            kill -KILL -- "-$job" 2>/dev/null || true
            wait "$job" 2>/dev/null || true
            return 124
        fi
        ticks=$((ticks - 1))
        sleep 0.2
    done
    wait "$job" 2>/dev/null || rc=$?
    return "$rc"
}

# guest-folders.sh in the machine. Every value is an argument of its own, never
# part of a command string.
guest_folders() {
    guest bash "${GUEST_CHECKOUT}/bin/vm/guest-folders.sh" "$@" </dev/null 2>/dev/null
}

# What it prints, into the file $1: no more than one byte over the limit.
guest_requests_into() {
    guest_folders requests --json | head -c $((MACHINE_MAX_BYTES + 1)) > "$1"
}

guest_folders_quietly() {
    guest_folders "$@" >/dev/null
}

valid_request_id() {
    case "$1" in ??????????) ;; *) return 1 ;; esac
    case "$1" in *[!0-9a-f]*) return 1 ;; esac
}

valid_folder_id() {
    case "$1" in ????????) ;; *) return 1 ;; esac
    case "$1" in *[!0-9a-f]*) return 1 ;; esac
}

# MACHINE_LINE: the requests and stops of the machine, as it wrote them.
# Fails when there is no usable answer; the line is then the empty one.
read_machine_requests() {
    local file out="" rc=0
    MACHINE_LINE="$NO_REQUESTS"
    [ "$(vm_lima_status)" = Running ] || return 1
    mkdir -p "$APP_SUPPORT"
    file="$(umask 077; mktemp "${APP_SUPPORT}/requests.XXXXXX")" || return 1
    run_bounded "$MACHINE_SECONDS" guest_requests_into "$file" || rc=$?
    # "tail" for the last line: bash 3.2 takes seconds to cut 64 kB itself.
    if [ "$rc" = 0 ] && [ "$(($(wc -c < "$file")))" -le "$MACHINE_MAX_BYTES" ]; then
        out="$(tail -n 1 "$file")"
    fi
    rm -f "$file"
    case "$out" in *[[:cntrl:]]*) return 1 ;; esac
    case "$out" in
        '{"requests":['*'],"stops":['*']}') ;;
        *) return 1 ;;
    esac
    MACHINE_LINE="$out"
}

# The kept answers that are not too old, in A_ID, A_STATE, A_FOLDER and A_TIME
# (A_N lines). A line that is not wholly right is no answer.
load_answers() {
    local id state folder time now
    now="$(date +%s)"
    A_N=0
    A_ID=() A_STATE=() A_FOLDER=() A_TIME=()
    while IFS="$TAB" read -r id state folder time || [ -n "$id" ]; do
        valid_request_id "$id" || continue
        case "$state" in
            allowed) valid_folder_id "$folder" || continue ;;
            refused|failed) [ "$folder" = - ] || continue ;;
            *) continue ;;
        esac
        case "$time" in ''|*[!0-9]*) continue ;; esac
        [ "${#time}" -le 12 ] && [ $((now - 10#$time)) -le "$ANSWER_MAX_AGE" ] || continue
        A_ID[A_N]="$id"
        A_STATE[A_N]="$state"
        A_FOLDER[A_N]="$folder"
        A_TIME[A_N]="$time"
        A_N=$((A_N + 1))
    done <<< "$(read_file "$ANSWERS")"
}

answer_line() {
    printf '%s\t%s\t%s\t%s' "${A_ID[$1]}" "${A_STATE[$1]}" "${A_FOLDER[$1]}" "${A_TIME[$1]}"
}

# Write the answers without the line $1, and then the line $2 if there is one.
# The caller holds LIST_LOCK.
save_answers() {
    local drop="$1" add="${2:-}" tmp i=0 line
    tmp="${ANSWERS}.new.$$"
    load_answers
    (
        umask 077
        : > "$tmp"
        while [ "$i" -lt "$A_N" ]; do
            line="$(answer_line "$i")"
            # "$drop" is a whole line, or a request id for every line of it.
            if [ "$line" != "$drop" ] && [ "${A_ID[i]}" != "$drop" ]; then
                printf '%s\n' "$line" >> "$tmp"
            fi
            i=$((i + 1))
        done
        [ -z "$add" ] || printf '%s\n' "$add" >> "$tmp"
    )
    chmod 0600 "$tmp"
    mv -f "$tmp" "$ANSWERS"
}

# What the Mac's own list says about the folder $1, at this moment: SEND_STATE
# is "gone", "ok" (the machine runs with it), "missing" or "pending".
folder_for_answer() {
    local at level
    SEND_STATE="gone"
    load_list
    at="$(list_index "$1")" || return 0
    SEND_NAME="${F_PATH[at]##*/}"
    SEND_MOUNT="${F_MOUNT[at]}"
    SEND_LEVEL="${F_LEVEL[at]}"
    SEND_STATE="missing"
    entry_usable "${F_PATH[at]}" || return 0
    SEND_STATE="pending"
    mounted_as_listed "$at" "$(config_mounts "$(config_file)")" || return 0
    load_list "$SHARED_APPLIED"
    at="$(list_index "$1")" || return 0
    [ "${F_LEVEL[at]}" = "$SEND_LEVEL" ] || return 0
    SEND_STATE="ok"
}

# Send the kept answer $1 (an index into A_*) to the machine, which runs. Exit
# codes 0 and 3 of its script end the matter; anything else keeps the line.
# "now": the change for it has just been made, so a folder that is not there
# did not work. Returns 124 when the machine gave no answer in time.
send_answer() {
    local id="${A_ID[$1]}" state="${A_STATE[$1]}" folder="${A_FOLDER[$1]}" when="${2:-later}"
    local line rc=0
    line="$(answer_line "$1")"
    if [ "$state" = allowed ]; then
        folder_for_answer "$folder"
        case "$SEND_STATE" in
            ok) ;;
            gone) state="failed" ;;
            missing) [ "$when" = now ] || return 0; state="failed" ;;
            *) return 0 ;;
        esac
    fi
    if [ "$state" = allowed ]; then
        run_bounded "$MACHINE_SECONDS" guest_folders_quietly settle "$id" allowed \
            --name "$SEND_NAME" --mount "$SEND_MOUNT" --level "$SEND_LEVEL" || rc=$?
    else
        run_bounded "$MACHINE_SECONDS" guest_folders_quietly settle "$id" "$state" || rc=$?
    fi
    case "$rc" in
        0|3)
            lock_acquire "$LIST_LOCK"
            save_answers "$line"
            lock_release "$LIST_LOCK"
            ;;
        124) return 124 ;;
    esac
    return 0
}

# Every kept answer, or with $1 the one for that request.
send_answers() {
    local only="${1:-}" when="${2:-later}" i=0 n
    [ "$(vm_lima_status)" = Running ] || return 0
    load_answers
    n="$A_N"
    local wanted=()
    while [ "$i" -lt "$n" ]; do wanted[i]="${A_ID[i]}"; i=$((i + 1)); done
    i=0
    while [ "$i" -lt "$n" ]; do
        if [ -z "$only" ] || [ "${wanted[i]}" = "$only" ]; then
            load_answers   # a line may be gone or replaced meanwhile
            local j=0
            while [ "$j" -lt "$A_N" ] && [ "${A_ID[j]}" != "${wanted[i]}" ]; do j=$((j + 1)); done
            # A machine that does not answer is not asked again in this run.
            [ "$j" -ge "$A_N" ] || send_answer "$j" "$when" || return 0
        fi
        i=$((i + 1))
    done
}

folders_requests() {
    local kept="" i=0 unanswered=0
    [ "$#" = 1 ] && [ "$1" = --json ] || die 2 "folders requests needs --json." "args"
    if [ -f "$ANSWERS" ]; then
        lock_acquire "$LIST_LOCK"
        save_answers ""   # drops what is too old
        lock_release "$LIST_LOCK"
        send_answers
    fi
    read_machine_requests || unanswered=1
    printf '%s\n' "$MACHINE_LINE"
    load_answers
    while [ "$i" -lt "$A_N" ]; do
        kept="${kept}${kept:+ }${A_ID[i]}"
        i=$((i + 1))
    done
    printf '%s\n' "$kept"
    [ "$unanswered" = 0 ] || warn "$NO_ANSWER"
}

folders_settle() {
    local id state folder="-" later=0
    [ $# -ge 2 ] || die 2 "folders settle needs a request id and an answer." "args"
    id="$1"
    state="$2"
    shift 2
    valid_request_id "$id" || die 2 "This is not a request id." "args"
    case "$state" in
        allowed)
            [ $# -ge 1 ] && valid_folder_id "$1" || die 2 "allowed needs the id of a shared folder." "args"
            folder="$1"
            shift
            if [ "${1:-}" = --later ]; then later=1; shift; fi
            ;;
        refused|failed) ;;
        *) die 2 "The answer is allowed, refused or failed." "args" ;;
    esac
    [ $# -eq 0 ] || die 2 "Unknown option for folders settle: $1" "args"
    lock_acquire "$LIST_LOCK"
    # Written before it is sent, so that it is not lost. One line for a request.
    save_answers "$id" "${id}${TAB}${state}${TAB}${folder}${TAB}$(date +%s)"
    lock_release "$LIST_LOCK"
    [ "$later" = 1 ] || send_answers "$id" now
}

# "https://host" or "https://host:port" in lower case and nothing else: no path,
# user name, query or space, and a name, never an IP address.
valid_approve_address() {
    local LC_ALL=C rest host port label IFS
    case "$1" in https://*) ;; *) return 1 ;; esac
    rest="${1#https://}"
    case "$rest" in ''|*[!abcdefghijklmnopqrstuvwxyz0123456789.:-]*) return 1 ;; esac
    host="${rest%%:*}"
    if [ "$rest" != "$host" ]; then
        port="${rest#*:}"
        case "$port" in ''|0*|*[!0123456789]*) return 1 ;; esac
        [ "${#port}" -le 5 ] && [ "$port" -le 65535 ] || return 1
    fi
    [ -n "$host" ] && [ "${#host}" -le 253 ] || return 1
    # No empty label, and no label that begins or ends with "-".
    case ".${host}." in *..*|*.-*|*-.*) return 1 ;; esac
    case "${host##*.}" in *[!0123456789]*) ;; *) return 1 ;; esac
    IFS=.
    for label in $host; do
        [ "${#label}" -le 63 ] || return 1
    done
}

# Where a request can be answered from another device, for the link on the card
# in Discord. The app says it after a change and after each start of the
# machine; "none" takes the link away.
folders_approve_address() {
    [ $# -eq 1 ] || die 2 "folders approve-address needs an address or none." "args"
    [ "$1" = none ] || valid_approve_address "$1" \
        || die 2 "This is not an address: give https://host, or none." "args"
    [ "$(vm_lima_status)" = Running ] || die 1 "The virtual machine is not running." "folders"
    run_bounded "$MACHINE_SECONDS" guest_folders_quietly address "$1" \
        || die 1 "The virtual machine did not take the address." "folders"
}

# "Stop sharing" from the dashboard. The person confirmed it there and it gives
# less access, so nothing is asked here. The machine can ask for this without
# the person: the result is less access and one restart, and the list has at
# most MAX_FOLDERS folders.
folders_stops() {
    local pairs id mount i removed=0 part
    # In variables: bash 3.2 misreads such quoting inside "$(...)".
    local mark='],"stops":['
    local whole='\{"id":"[0-9a-f]{10}","mount":"[^"\\]{0,255}"\}'
    trap '' PIPE
    while [ $# -gt 0 ]; do
        case "$1" in
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for folders stops: $1" "args" ;;
        esac
    done
    read_machine_requests || true
    # Only a whole {"id":"…","mount":"…"} of plain text counts, and no more of
    # them than can matter.
    part="${MACHINE_LINE##*"$mark"}"
    pairs="$(printf '%s\n' "$part" | grep -oE "$whole" | head -n $((2 * MAX_FOLDERS)) || true)"
    while IFS='"' read -r _ _ _ id _ _ _ mount _; do
        valid_request_id "$id" || continue
        lock_acquire "$LIST_LOCK"
        load_list
        i=0
        while [ "$i" -lt "$F_N" ] && [ "${F_MOUNT[i]}" != "$mount" ]; do i=$((i + 1)); done
        if [ "$i" -lt "$F_N" ]; then
            # From the list first, and only then does the machine hear of it.
            local gone="${F_ID[i]}"
            rewrite_list "$SHARED_LIST" "$gone"
            rewrite_list "$SHARED_APPLIED" "$gone"
            removed=1
        fi
        lock_release "$LIST_LOCK"
        run_bounded "$MACHINE_SECONDS" guest_folders_quietly stopped "$id" || true
    done <<< "$pairs"
    if [ "$removed" = 0 ]; then
        emit "folders" "done" "Nothing to change." 100
        return 0
    fi
    # Less access: no wait for the current work, and no way back.
    folders_apply
}

cmd_folders() {
    local verb="${1:-}"
    [ $# -eq 0 ] || shift
    case "$verb" in
        list)   folders_list "$@" ;;
        check)  folders_check "$@" ;;
        places) folders_places "$@" ;;
        add)    folders_add "$@" ;;
        set)    folders_set "$@" ;;
        remove) folders_remove "$@" ;;
        apply)  folders_apply "$@" ;;
        requests) folders_requests "$@" ;;
        settle) folders_settle "$@" ;;
        stops)  folders_stops "$@" ;;
        approve-address) folders_approve_address "$@" ;;
        *) die 2 "folders needs one of: list, check, add, set, remove, apply, requests, settle, stops, approve-address." "args" ;;
    esac
}

# "--folder" of create. Every one is checked before anything is downloaded.
C_N=0
C_PATH=()
C_LEVEL=()

add_create_folder() {
    local level="${1%%:*}" path="${1#*:}"
    case "$1" in
        look:*|change:*) ;;
        *) die 2 "--folder takes look:PATH or change:PATH." "args" ;;
    esac
    C_PATH[C_N]="$path"
    C_LEVEL[C_N]="$level"
    C_N=$((C_N + 1))
}

# The --folder entries, against the list that is here. A folder that is listed
# already stays as it is, except that it can get the lower level. With "save",
# the list is written.
merge_create_folders() {
    local save="$1" i=0 j real
    load_list
    while [ "$i" -lt "$C_N" ]; do
        check_folder "${C_PATH[i]}" || die 3 "$REASON" "folders"
        real="$REAL"
        j=0
        while [ "$j" -lt "$F_N" ] && ! same_folder "$real" "${F_PATH[j]}"; do j=$((j + 1)); done
        if [ "$j" -lt "$F_N" ]; then
            [ "${C_LEVEL[i]}" != look ] || F_LEVEL[j]="look"
        else
            check_addition "${C_PATH[i]}" || die 3 "$REASON" "folders"
            append_folder "$REAL" "${C_LEVEL[i]}"
        fi
        i=$((i + 1))
    done
    [ "$save" != save ] || save_list
}

cmd_create() {
    local memory="" disk="" cpus="" lan=0 branch="$DEFAULT_BRANCH"
    local mode="" answers=""

    while [ $# -gt 0 ]; do
        case "$1" in
            --memory)        memory="${2:?--memory needs a value}"; shift 2 ;;
            --memory=*)      memory="${1#--memory=}"; shift ;;
            --disk)          disk="${2:?--disk needs a value}"; shift 2 ;;
            --disk=*)        disk="${1#--disk=}"; shift ;;
            --cpus)          cpus="${2:?--cpus needs a value}"; shift 2 ;;
            --cpus=*)        cpus="${1#--cpus=}"; shift ;;
            --lan)           lan=1; shift ;;
            --branch)        branch="${2:?--branch needs a value}"; shift 2 ;;
            --branch=*)      branch="${1#--branch=}"; shift ;;
            --cli)           mode="cli"; shift ;;
            --gui)           mode="gui"; shift ;;
            --answers)       answers="${2:?--answers needs a file}"; shift 2 ;;
            --answers=*)     answers="${1#--answers=}"; shift ;;
            --folder)        add_create_folder "${2:?--folder needs look:PATH or change:PATH}"; shift 2 ;;
            --folder=*)      add_create_folder "${1#--folder=}"; shift ;;
            --progress-json) PROGRESS_JSON=1; shift ;;
            -h|--help)       usage; exit 0 ;;
            *) die 2 "Unknown option for create: $1" "args" ;;
        esac
    done

    check_platform

    local h_mem h_cpus h_disk
    h_mem="$(host_memory_gib)"
    h_cpus="$(host_cpus)"
    h_disk="$(host_disk_free_gib)"

    if [ -z "$memory" ]; then
        memory="$(default_memory_gib "$h_mem")"
    fi
    if [ -z "$disk" ]; then
        disk="30"
    fi
    if [ -z "$cpus" ]; then
        cpus="2"
    fi

    validate_positive_int "--memory" "$memory"
    validate_positive_int "--disk" "$disk"
    validate_positive_int "--cpus" "$cpus"

    if [ -n "$answers" ]; then
        [ -f "$answers" ] || die 2 "Answers file not found: ${answers}" "args"
    fi
    merge_create_folders check

    ensure_lima
    local bin
    bin="$(limactl_bin)" || die 1 "limactl not found after installation." "lima"

    local tpl
    tpl="$(find_template)" || die 1 "Could not find vm/lima/karakos.yaml template." "vm"

    mkdir -p "$LIMA_HOME" "$APP_SUPPORT/bin" "$APP_SUPPORT/vm-template"
    local installed_script="${APP_SUPPORT}/bin/karakos-vm.sh"
    if [ "$SCRIPT_PATH" != "$installed_script" ]; then
        cp "$SCRIPT_PATH" "$installed_script"
        chmod 0755 "$installed_script"
    fi
    local installed_tpl="${APP_SUPPORT}/vm-template/karakos.yaml"
    if [ "$tpl" != "$installed_tpl" ]; then
        cp "$tpl" "$installed_tpl"
    fi

    # limactl only takes a file whose name ends in .yaml.
    local cfg_tmp="${APP_SUPPORT}/vm-template/instance.yaml"
    build_instance_config "$tpl" "$cfg_tmp" "$memory" "$disk" "$cpus" "$lan"

    lock_acquire "$VM_LOCK"
    lock_acquire "$LIST_LOCK"
    PROTECTED_READY=0   # the app folder and Lima's are there now
    START_SERVICES=0
    merge_create_folders save
    lock_release "$LIST_LOCK"
    build_plan

    local folder_failed=0 up=0
    if vm_exists; then
        emit "vm" "running" "Starting the Karakos virtual machine that is already here. Its size stays as it is." 30
        # New folders need a restart.
        if [ "$(vm_lima_status)" = Running ] && config_differs; then
            "$bin" stop "$VM_NAME" >&2 || { rm -f "$cfg_tmp"; die 1 "Could not stop the Karakos virtual machine." "vm"; }
        fi
        bring_up || up=$?
    else
        emit "vm" "running" "Creating the Karakos virtual machine (${cpus} CPUs, ${memory} GiB memory, ${disk} GiB disk)." 30
        # A list left from before says nothing about a machine that is not there.
        rm -f "$SHARED_APPLIED"
        NEW_CONFIG="$cfg_tmp"
        bring_up || up=$?
    fi
    case "$up" in
        0) ;;
        7) folder_failed=1 ;;
        *)
            rm -f "$cfg_tmp"
            [ -n "$NEW_CONFIG" ] && die 1 "Could not create the Karakos virtual machine." "vm"
            die 1 "Could not start the Karakos virtual machine." "vm"
            ;;
    esac
    NEW_CONFIG=""
    rm -f "$cfg_tmp"
    emit "vm" "done" "Karakos virtual machine is running." 50

    emit "bootstrap" "running" "Setting up Karakos inside the virtual machine." 55
    local boot_args=""
    if [ "$PROGRESS_JSON" = 1 ]; then
        boot_args="--progress-json"
    fi
    local rc=0
    guest sudo env \
        "KARAKOS_REPO_URL=${KARAKOS_REPO_URL}" \
        "KARAKOS_BRANCH=${branch}" \
        bash -s -- $boot_args <<EOF | scale_progress 55 90 || rc=$?
set -euo pipefail
cd /
# The newest script first: the copy in the clone may hold the fault that stopped an earlier run.
boot="\$(mktemp)"
curl -fsSL "https://raw.githubusercontent.com/${KARAKOS_REPO}/${branch}/bin/vm/guest-bootstrap.sh" -o "\$boot" \\
    || cp "${GUEST_CHECKOUT}/bin/vm/guest-bootstrap.sh" "\$boot" || exit 5
bash "\$boot" ${boot_args} < /dev/null
rm -f "\$boot"
EOF
    if [ "$rc" != 0 ]; then
        [ "$rc" = 5 ] || rc=1
        die "$rc" "Karakos could not be set up inside the virtual machine. Run create again: it goes on where it stopped." "bootstrap"
    fi
    emit "bootstrap" "done" "Karakos is ready inside the virtual machine." 90

    if [ -n "$answers" ]; then
        if [ -n "$mode" ]; then
            emit "answers" "running" "Copying answers file into the virtual machine." 92
            guest bash "${GUEST_CHECKOUT}/bin/vm/guest-answers.sh" < "$answers" >&2 \
                || die 1 "Could not copy the answers file into the virtual machine." "answers"
            emit "answers" "done" "Answers file copied." 94
        else
            emit "answers" "running" "Setting up Karakos from the answers file." 92
            guest bash "${GUEST_CHECKOUT}/bin/vm/guest-answers.sh" --install < "$answers" >&2 \
                || die 1 "Karakos could not be set up from the answers file. The lines above say why." "answers"
            emit "answers" "done" "Karakos is set up." 97
        fi
    fi

    install_launch_agent "$installed_script"
    emit "autostart" "done" "Configured Karakos to start when you log in." 98
    write_folders_info
    lock_release "$VM_LOCK"

    if [ "$mode" = "cli" ]; then
        "$bin" shell --tty=true --workdir / "$VM_NAME" -- bash -c \
            "if [ -x '${GUEST_CHECKOUT}/.venv/bin/python3' ]; then exec '${GUEST_CHECKOUT}/.venv/bin/python3' '${GUEST_CHECKOUT}/bin/setup-cli.py'; else exec python3 '${GUEST_CHECKOUT}/bin/setup-cli.py'; fi"
    elif [ "$mode" = "gui" ]; then
        local url
        url="$(cmd_setup_url)" || die 1 "Could not get the setup URL from the virtual machine." "setup-url"
        open_url_in_browser "$url"
    fi

    [ "$folder_failed" = 0 ] || die 7 "$ROLLBACK_SENTENCE" "folders"
    emit "create" "done" "Karakos virtual machine is ready." 100
}

cmd_start() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for start: $1" "args" ;;
        esac
    done
    check_platform
    local bin
    bin="$(limactl_bin)" || die 1 "Lima is not installed. Run create first." "start"
    emit "start" "running" "Starting Karakos virtual machine." 20
    # Lima would make a machine of its own for an unknown name, with the home
    # folder mounted.
    vm_exists || die 1 "There is no Karakos virtual machine. Run create first." "start"
    lock_acquire "$VM_LOCK"
    refresh_installed_script
    build_plan
    # The services start with the machine; this covers a machine that was already up.
    local rc=0
    bring_up || rc=$?
    case "$rc" in
        0)
            # A running machine with changes that wait keeps what it was told.
            config_differs || write_folders_info
            ;;
        7)
            write_folders_info
            die 7 "$ROLLBACK_SENTENCE" "start"
            ;;
        *) die 1 "$FAIL_TEXT" "start" ;;
    esac
    emit "start" "done" "Karakos virtual machine is running." 100
}

cmd_stop() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --progress-json) PROGRESS_JSON=1; shift ;;
            *) die 2 "Unknown option for stop: $1" "args" ;;
        esac
    done
    check_platform
    local bin
    bin="$(limactl_bin)" || die 1 "Lima is not installed." "stop"
    emit "stop" "running" "Stopping Karakos virtual machine." 20
    "$bin" stop "$VM_NAME" >&2 || die 1 "Could not stop the Karakos virtual machine." "stop"
    emit "stop" "done" "Karakos virtual machine is stopped." 100
}

cmd_status() {
    local as_json=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --json) as_json=1; shift ;;
            *) die 2 "Unknown option for status: $1" "args" ;;
        esac
    done

    local h_mem h_cpus h_disk def_mem def_disk def_cpus
    h_mem="$(host_memory_gib)"
    h_cpus="$(host_cpus)"
    h_disk="$(host_disk_free_gib)"
    def_mem="$(default_memory_gib "$h_mem")"
    def_disk=30
    def_cpus=2

    local lstatus state="absent" setup_done="false" dashboard_url="" version=""
    lstatus="$(vm_lima_status)"
    case "$lstatus" in
        absent)  state="absent" ;;
        Stopped) state="stopped" ;;
        Running)
            state="running"
            local guest_json
            guest_json="$(guest bash "${GUEST_CHECKOUT}/bin/vm/guest-status.sh" 2>/dev/null || true)"
            if [ -n "$guest_json" ]; then
                setup_done="$(json_field "$guest_json" setup_done)"
                [ "$setup_done" = "true" ] || setup_done="false"
                dashboard_url="$(json_field "$guest_json" dashboard_url)"
                version="$(json_field "$guest_json" version)"
                # Before setup nothing of Karakos runs yet, and that is not "stopped".
                [ "$setup_done" = "false" ] || state="$(json_field "$guest_json" state)"
            fi
            ;;
        *) state="starting" ;;
    esac

    load_list

    if [ "$as_json" = 1 ]; then
        printf '{"state":"%s","setup_done":%s,"dashboard_url":"%s","version":"%s","defaults":{"memory":%d,"disk":%d,"cpus":%d},"host":{"memory":%d,"disk_free":%d,"cpus":%d},"folders":%d}\n' \
            "$(json_escape "$state")" \
            "$setup_done" \
            "$(json_escape "$dashboard_url")" \
            "$(json_escape "$version")" \
            "$def_mem" "$def_disk" "$def_cpus" \
            "$h_mem" "$h_disk" "$h_cpus" "$F_N"
    else
        printf 'State: %s\n' "$state"
        printf 'Setup done: %s\n' "$setup_done"
        [ -n "$dashboard_url" ] && printf 'Dashboard: %s\n' "$dashboard_url"
        [ -n "$version" ] && printf 'Version: %s\n' "$version"
        printf 'Defaults: %d CPUs, %d GiB memory, %d GiB disk\n' "$def_cpus" "$def_mem" "$def_disk"
        printf 'Shared folders: %d\n' "$F_N"
    fi
}

cmd_url() {
    local status_json url
    status_json="$(cmd_status --json)"
    url="$(json_field "$status_json" dashboard_url)"
    if [ -z "$url" ]; then
        die 1 "No dashboard address is available yet." "url"
    fi
    printf '%s\n' "$url"
}

cmd_open() {
    local url
    url="$(cmd_url)"
    open_url_in_browser "$url"
}

cmd_setup_url() {
    check_platform
    local url
    limactl_bin >/dev/null || die 1 "Lima is not installed." "setup-url"
    url="$(guest bash "${GUEST_CHECKOUT}/bin/vm/guest-setup-url.sh" 2>/dev/null || true)"
    if [ -z "$url" ]; then
        die 1 "The setup page is not running. Karakos may be set up already." "setup-url"
    fi
    printf '%s\n' "$url"
}

cmd_password() {
    check_platform
    if [ ! -t 1 ]; then
        printf '%s\n' "Dashboard password is not printed because output is not a terminal." >&2
        exit 1
    fi
    local bin
    bin="$(limactl_bin)" || die 1 "Lima is not installed." "password"
    guest bash -c \
        "grep -E '^DASHBOARD_PASSWORD=' '${GUEST_CHECKOUT}/config/.env' | tail -n1 | cut -d= -f2- | sed \"s/^[\\\"']//; s/[\\\"']\$//\""
}

cmd_logs() {
    check_platform
    local bin
    bin="$(limactl_bin)" || die 1 "Lima is not installed." "logs"
    if [ -t 1 ]; then
        "$bin" shell --tty=true --workdir / "$VM_NAME" -- journalctl --user -u 'karakos-*' -f
    else
        guest journalctl --user -u 'karakos-*' -n 100 --no-pager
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
    check_platform
    local bin
    bin="$(limactl_bin)" || die 1 "Lima is not installed." "upgrade"
    emit "upgrade" "running" "Upgrading Karakos inside the virtual machine." 20
    guest env "KARAKOS_REF=${branch}" bash "${GUEST_CHECKOUT}/bin/native-upgrade.sh" >&2 \
        || die 1 "Could not upgrade Karakos." "upgrade"
    emit "upgrade" "done" "Karakos upgrade complete." 100
}

cmd_uninstall() {
    local yes=0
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
        printf 'This removes the Karakos virtual machine, launch agent, and Karakos folder.\n'
        printf 'Type karakos to confirm: '
        local reply=""
        read -r reply || true
        if [ "$reply" != "karakos" ]; then
            printf 'Cancelled.\n'
            exit 0
        fi
    fi

    emit "uninstall" "running" "Removing Karakos virtual machine and startup item." 20
    remove_launch_agent

    local bin
    if bin="$(limactl_bin)"; then
        "$bin" stop -f "$VM_NAME" >/dev/null 2>&1 || true
        "$bin" delete -f "$VM_NAME" >/dev/null 2>&1 || true
    fi

    # Remove only Karakos's own paths.
    if [ -n "$LIMA_HOME" ] && [ -d "$LIMA_HOME" ]; then
        rm -rf "$LIMA_HOME"
    fi
    if [ -n "$APP_SUPPORT" ] && [ -d "$APP_SUPPORT" ]; then
        rm -rf "$APP_SUPPORT"
    fi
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
        folders)   cmd_folders "$@" ;;
        -h|--help|help) usage; exit 0 ;;
        *) die 2 "Unknown command: ${verb}" "args" ;;
    esac
}

main "$@"
