#!/usr/bin/env bash
# Karakos Lima VM controller for macOS.
# Usage:
#   karakos-vm.sh create [--memory GiB] [--disk GiB] [--cpus N] [--lan]
#                        [--branch REF] [--cli | --gui] [--answers FILE]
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
#
# Exit codes:
#   0  done
#   2  usage error
#   3  needs a restart of the computer
#   4  not supported on this computer
#   5  download or checksum failure
#   1  anything else
#
# Keep to bash 3.2 syntax (macOS ships bash 3.2).

set -euo pipefail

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
        printf '{"step":"%s","status":"%s","text":"%s","percent":%s}\n' \
            "$(json_escape "$step")" \
            "$(json_escape "$status")" \
            "$(json_escape "$text")" \
            "$pct_json"
    else
        printf '%s\n' "$text"
    fi
}

die() {
    local code="$1" msg="$2" step="${3:-error}"
    if [ "$PROGRESS_JSON" = 1 ]; then
        emit "$step" "failed" "$msg" "null"
    fi
    printf 'Error: %s\n' "$msg" >&2
    exit "$code"
}

usage() {
    sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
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

vm_exists() {
    local bin
    bin="$(limactl_bin)" || return 1
    "$bin" list --format '{{.Name}}' 2>/dev/null | grep -qx "$VM_NAME"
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

    if vm_exists; then
        emit "vm" "running" "Starting the Karakos virtual machine that is already here. Its size stays as it is." 30
        "$bin" start --tty=false "$VM_NAME" >&2 || { rm -f "$cfg_tmp"; die 1 "Could not start the Karakos virtual machine." "vm"; }
    else
        emit "vm" "running" "Creating the Karakos virtual machine (${cpus} CPUs, ${memory} GiB memory, ${disk} GiB disk)." 30
        "$bin" start --name="$VM_NAME" --tty=false "$cfg_tmp" >&2 \
            || { rm -f "$cfg_tmp"; die 1 "Could not create the Karakos virtual machine." "vm"; }
    fi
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

    if [ "$mode" = "cli" ]; then
        "$bin" shell --tty=true --workdir / "$VM_NAME" -- bash -c \
            "if [ -x '${GUEST_CHECKOUT}/.venv/bin/python3' ]; then exec '${GUEST_CHECKOUT}/.venv/bin/python3' '${GUEST_CHECKOUT}/bin/setup-cli.py'; else exec python3 '${GUEST_CHECKOUT}/bin/setup-cli.py'; fi"
    elif [ "$mode" = "gui" ]; then
        local url
        url="$(cmd_setup_url)" || die 1 "Could not get the setup URL from the virtual machine." "setup-url"
        open_url_in_browser "$url"
    fi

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
    "$bin" start --tty=false "$VM_NAME" >&2 || die 1 "Could not start the Karakos virtual machine." "start"
    # The services start with the machine; this covers a machine that was already up.
    guest bash -c "[ ! -f '${GUEST_CHECKOUT}/config/.env' ] || systemctl --user start karakos.target" >&2 \
        || die 1 "The virtual machine runs, but Karakos did not start in it." "start"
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

    if [ "$as_json" = 1 ]; then
        printf '{"state":"%s","setup_done":%s,"dashboard_url":"%s","version":"%s","defaults":{"memory":%d,"disk":%d,"cpus":%d},"host":{"memory":%d,"disk_free":%d,"cpus":%d}}\n' \
            "$(json_escape "$state")" \
            "$setup_done" \
            "$(json_escape "$dashboard_url")" \
            "$(json_escape "$version")" \
            "$def_mem" "$def_disk" "$def_cpus" \
            "$h_mem" "$h_disk" "$h_cpus"
    else
        printf 'State: %s\n' "$state"
        printf 'Setup done: %s\n' "$setup_done"
        [ -n "$dashboard_url" ] && printf 'Dashboard: %s\n' "$dashboard_url"
        [ -n "$version" ] && printf 'Version: %s\n' "$version"
        printf 'Defaults: %d CPUs, %d GiB memory, %d GiB disk\n' "$def_cpus" "$def_mem" "$def_disk"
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
        -h|--help|help) usage; exit 0 ;;
        *) die 2 "Unknown command: ${verb}" "args" ;;
    esac
}

main "$@"
