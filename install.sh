#!/usr/bin/env bash
# Karakos Installer for Linux/macOS
# Run: curl -fsSL https://raw.githubusercontent.com/mcarmody/karakos-package/main/install.sh | bash
# Or:  bash install.sh
#
# Override the upstream source via env vars (useful for forks):
#   KARAKOS_REPO=user/repo  bash install.sh
#   KARAKOS_BRANCH=develop  bash install.sh   # default: main (releases only)
#
# Unattended install (no prompts; see docs/answers.example.json):
#   bash install.sh --answers answers.json    # or KARAKOS_ANSWERS=answers.json
#   curl -fsSL .../install.sh | bash -s -- --answers answers.json
#
# Native install (no Docker; a dedicated host with systemd, see docs/NATIVE.md):
#   bash install.sh --native
#
# macOS installs in a Lima virtual machine by default (--vm). Pass --docker to
# use Docker Desktop instead. VM options passed through to karakos-vm.sh:
#   --memory GiB --disk GiB --cpus N --lan --cli --gui --branch REF --answers FILE

set -euo pipefail

INSTALL_DIR="${KARAKOS_DIR:-$HOME/karakos}"
KARAKOS_REPO="${KARAKOS_REPO:-mcarmody/karakos-package}"
KARAKOS_REPO_URL="${KARAKOS_REPO_URL:-https://github.com/${KARAKOS_REPO}.git}"
# Installers always get a release. `main` only changes through a release PR; the
# default branch of the repo is `develop`, so name the branch rather than rely on it.
KARAKOS_BRANCH="${KARAKOS_BRANCH:-main}"
ANSWERS_FILE="${KARAKOS_ANSWERS:-}"
NATIVE="${KARAKOS_NATIVE:-0}"
INSTALL_MODE=""
VM_MEMORY=""
VM_DISK=""
VM_CPUS=""
VM_LAN=0
VM_SETUP_MODE=""
VM_PROGRESS_JSON=0

while [ $# -gt 0 ]; do
    case "$1" in
        --answers)       ANSWERS_FILE="${2:?--answers needs a file}"; shift 2 ;;
        --answers=*)     ANSWERS_FILE="${1#--answers=}"; shift ;;
        --native)        NATIVE=1; shift ;;
        --vm)            INSTALL_MODE="vm"; shift ;;
        --docker)        INSTALL_MODE="docker"; shift ;;
        --memory)        VM_MEMORY="${2:?--memory needs a value}"; shift 2 ;;
        --memory=*)      VM_MEMORY="${1#--memory=}"; shift ;;
        --disk)          VM_DISK="${2:?--disk needs a value}"; shift 2 ;;
        --disk=*)        VM_DISK="${1#--disk=}"; shift ;;
        --cpus)          VM_CPUS="${2:?--cpus needs a value}"; shift 2 ;;
        --cpus=*)        VM_CPUS="${1#--cpus=}"; shift ;;
        --lan)           VM_LAN=1; shift ;;
        --cli)           VM_SETUP_MODE="cli"; shift ;;
        --gui)           VM_SETUP_MODE="gui"; shift ;;
        --branch)        KARAKOS_BRANCH="${2:?--branch needs a value}"; shift 2 ;;
        --branch=*)      KARAKOS_BRANCH="${1#--branch=}"; shift ;;
        --progress-json) VM_PROGRESS_JSON=1; shift ;;
        -h|--help)       sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
    esac
done
if [ -n "$ANSWERS_FILE" ]; then
    # setup.sh runs from the clone, so hand it an absolute path
    [ -f "$ANSWERS_FILE" ] || { echo "install.sh: answers file not found: $ANSWERS_FILE" >&2; exit 2; }
    ANSWERS_FILE="$(cd "$(dirname "$ANSWERS_FILE")" && pwd)/$(basename "$ANSWERS_FILE")"
fi

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

log()  { echo -e "${GREEN}==>${NC} $*"; }
warn() { echo -e "${YELLOW}Warning:${NC} $*"; }
err()  { echo -e "${RED}Error:${NC} $*" >&2; }

echo ""
echo -e "${CYAN}================================${NC}"
echo -e "${CYAN}  Karakos Installer${NC}"
echo -e "${CYAN}================================${NC}"
echo ""

# --- Detect OS ---
OS="$(uname -s)"
case "$OS" in
    Linux*)  PLATFORM="linux" ;;
    Darwin*) PLATFORM="mac" ;;
    *)       err "Unsupported OS: $OS"; exit 1 ;;
esac

if [ "$PLATFORM" = "mac" ] && [ "$NATIVE" = 1 ]; then
    INSTALL_MODE="native"
    PY="${KARAKOS_PYTHON:-python3}"
    if ! command -v "$PY" >/dev/null 2>&1; then
        err "python3 not found (Python 3.11 or 3.12 is required for native mode on macOS)."
        exit 1
    fi
    PYVER=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "")
    case "$PYVER" in
        3.11|3.12) ;;
        *) err "Python ${PYVER:-unknown} is not supported; native mode needs Python 3.11 or 3.12. Install 3.12 and set KARAKOS_PYTHON=/path/to/python3.12."; exit 1 ;;
    esac
    if ! command -v git >/dev/null 2>&1; then
        err "git not found. Install git first, then re-run install.sh --native."
        exit 1
    fi
    if ! command -v node >/dev/null 2>&1; then
        err "node not found. Install Node.js first, then re-run install.sh --native."
        exit 1
    fi
    if ! command -v claude >/dev/null 2>&1; then
        err "the Claude CLI (claude) is not on PATH. Install it first (npm install -g @anthropic-ai/claude-code), then re-run install.sh --native."
        exit 1
    fi
fi

if [ "$PLATFORM" = "linux" ] && [ "$INSTALL_MODE" = "vm" ]; then
    err "The virtual machine installer is for macOS. On Linux, run install.sh (Docker) or install.sh --native."
    exit 4
fi

if [ "$PLATFORM" = "mac" ] && [ -z "$INSTALL_MODE" ]; then
    INSTALL_MODE="vm"
fi

if [ "$PLATFORM" = "mac" ] && [ "$INSTALL_MODE" = "vm" ]; then
    # An answers file without --cli or --gui installs without questions.
    if [ -z "$VM_SETUP_MODE" ] && [ -z "$ANSWERS_FILE" ]; then
        if (: < /dev/tty) 2>/dev/null; then
            read -p "Set up in your browser (recommended) or in this terminal? " -r VM_CHOICE < /dev/tty || VM_CHOICE=""
            case "$VM_CHOICE" in
                t*|T*|cli|CLI) VM_SETUP_MODE="cli" ;;
                *)             VM_SETUP_MODE="gui" ;;
            esac
        else
            VM_SETUP_MODE="gui"
        fi
    fi

    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    VM_SCRIPT="${SCRIPT_DIR}/bin/vm/karakos-vm.sh"
    if [ ! -f "$VM_SCRIPT" ]; then
        APP_SUPPORT="${KARAKOS_APP_SUPPORT:-${HOME}/Library/Application Support/Karakos}"
        mkdir -p "${APP_SUPPORT}/bin" "${APP_SUPPORT}/vm-template"
        VM_SCRIPT="${APP_SUPPORT}/bin/karakos-vm.sh"
        RAW_BASE="https://raw.githubusercontent.com/${KARAKOS_REPO}/${KARAKOS_BRANCH}"
        log "Downloading virtual machine installer..."
        curl -fsSL "${RAW_BASE}/bin/vm/karakos-vm.sh" -o "$VM_SCRIPT" || { err "Could not download karakos-vm.sh."; exit 5; }
        chmod +x "$VM_SCRIPT"
        curl -fsSL "${RAW_BASE}/vm/lima/karakos.yaml" -o "${APP_SUPPORT}/vm-template/karakos.yaml" || { err "Could not download karakos.yaml."; exit 5; }
    fi

    VM_ARGS=(create --branch "$KARAKOS_BRANCH")
    [ -n "$VM_SETUP_MODE" ] && VM_ARGS+=("--${VM_SETUP_MODE}")
    [ -n "$VM_MEMORY" ] && VM_ARGS+=(--memory "$VM_MEMORY")
    [ -n "$VM_DISK" ] && VM_ARGS+=(--disk "$VM_DISK")
    [ -n "$VM_CPUS" ] && VM_ARGS+=(--cpus "$VM_CPUS")
    [ "$VM_LAN" = 1 ] && VM_ARGS+=(--lan)
    [ -n "$ANSWERS_FILE" ] && VM_ARGS+=(--answers "$ANSWERS_FILE")
    [ "$VM_PROGRESS_JSON" = 1 ] && VM_ARGS+=(--progress-json)

    exec bash "$VM_SCRIPT" "${VM_ARGS[@]}"
fi

# --- Package manager ---
install_pkg() {
    local pkg="$1"
    if [ "$PLATFORM" = "mac" ]; then
        if command -v brew &>/dev/null; then
            brew install "$pkg"
        else
            err "Homebrew not found. Install it first: https://brew.sh"
            exit 1
        fi
    else
        if command -v apt-get &>/dev/null; then
            sudo apt-get update -qq && sudo apt-get install -y -qq "$pkg"
        elif command -v dnf &>/dev/null; then
            sudo dnf install -y "$pkg"
        elif command -v pacman &>/dev/null; then
            sudo pacman -S --noconfirm "$pkg"
        else
            err "No supported package manager found. Please install $pkg manually."
            exit 1
        fi
    fi
}

# --- Git ---
if ! command -v git &>/dev/null; then
    log "Installing git..."
    install_pkg git
else
    log "Git found: $(git --version)"
fi

if [ "$NATIVE" != 1 ]; then
# --- Docker ---
if ! command -v docker &>/dev/null; then
    log "Installing Docker..."
    if [ "$PLATFORM" = "mac" ]; then
        if command -v brew &>/dev/null; then
            brew install --cask docker
            log "Docker Desktop installed. Please launch it from Applications, then re-run this script."
            exit 0
        fi
    else
        curl -fsSL https://get.docker.com | sh
        sudo usermod -aG docker "$USER"
        # The new group is not visible to this shell, so `docker` is refused until the
        # user logs in again. Stop here with a clear instruction instead of failing the
        # daemon check below with a misleading hint.
        if ! docker info &>/dev/null 2>&1; then
            warn "Docker is installed, and $USER was added to the docker group."
            warn "That takes effect at your next login. Log out and back in (or reboot), then run this installer again."
            exit 0
        fi
    fi
else
    log "Docker found: $(docker --version)"
fi

# --- Check Docker is running ---
if ! docker info &>/dev/null 2>&1; then
    err "Docker is installed but not running."
    if [ "$PLATFORM" = "mac" ]; then
        err "Please launch Docker Desktop from Applications and wait for it to start."
    else
        err "Try: sudo systemctl start docker"
    fi
    exit 1
fi

# --- Docker Compose ---
if ! docker compose version &>/dev/null 2>&1; then
    err "Docker Compose v2 not found."
    err "Update Docker or install the compose plugin:"
    err "  https://docs.docker.com/compose/install/"
    exit 1
fi
log "Docker Compose available."

fi

# --- jq ---
if ! command -v jq &>/dev/null; then
    log "Installing jq..."
    install_pkg jq
else
    log "jq found."
fi

# --- curl ---
if ! command -v curl &>/dev/null; then
    log "Installing curl..."
    install_pkg curl
fi

# --- Clone ---
# Verify that $INSTALL_DIR actually looks like a karakos checkout before
# we offer to nuke it. Without this guard, a user who points
# KARAKOS_DIR at $HOME (or any pre-existing dir) and answers "y" loses
# everything in that directory.
is_karakos_dir() {
    local d="$1"
    [ -f "$d/setup.sh" ] && [ -d "$d/bin" ] && [ -d "$d/agents" ] && [ -f "$d/README.md" ]
}

if [ -d "$INSTALL_DIR" ]; then
    log "Directory $INSTALL_DIR already exists."
    if ! is_karakos_dir "$INSTALL_DIR"; then
        echo "  Refusing to overwrite: $INSTALL_DIR does not look like a karakos checkout"
        echo "  (missing setup.sh / bin/ / agents/ / README.md)."
        echo "  Move or remove it manually, or set KARAKOS_DIR to a different path."
        exit 1
    fi
    REPLY=n
    if [ -z "$ANSWERS_FILE" ]; then
        # Under `curl ... | bash` stdin is the script text, so ask on the terminal.
        # With no terminal at all the answer stays "n": keep the existing install.
        if (: < /dev/tty) 2>/dev/null; then
            read -p "  Overwrite existing karakos install? (y/N) " -n 1 -r < /dev/tty || REPLY=n
            echo
        else
            log "No terminal to ask on; keeping the existing installation."
        fi
    fi
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        rm -rf "$INSTALL_DIR"
        log "Cloning karakos ($KARAKOS_BRANCH) into $INSTALL_DIR..."
        git clone --branch "$KARAKOS_BRANCH" "$KARAKOS_REPO_URL" "$INSTALL_DIR"
    else
        log "Keeping existing installation."
    fi
else
    log "Cloning karakos ($KARAKOS_BRANCH) into $INSTALL_DIR..."
    git clone --branch "$KARAKOS_BRANCH" "$KARAKOS_REPO_URL" "$INSTALL_DIR"
fi

cd "$INSTALL_DIR"
chmod +x setup.sh

echo ""
echo -e "${CYAN}================================${NC}"
echo -e "${CYAN}  Prerequisites installed.${NC}"
echo -e "${CYAN}  Launching setup wizard...${NC}"
echo -e "${CYAN}================================${NC}"
echo ""

# Run setup with error handling
setup_exit=0
SETUP_ARGS=()
[ "$NATIVE" = 1 ] && SETUP_ARGS+=(--native)
[ -n "$ANSWERS_FILE" ] && SETUP_ARGS+=(--answers "$ANSWERS_FILE")
./setup.sh ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"} || setup_exit=$?

if [ "$setup_exit" -eq 0 ]; then
    echo ""
    log "Installation complete."
    if [ "$NATIVE" = 1 ]; then
        if [ "$PLATFORM" = "mac" ]; then
            echo -e "  Logs:  $INSTALL_DIR/logs/native/"
        else
            echo -e "  Logs:  journalctl --user -u 'karakos-*' -f"
        fi
    else
        echo -e "  Logs:  docker compose -f $INSTALL_DIR/config/docker-compose.yml logs -f"
    fi
    echo ""
else
    err "Setup wizard failed or was cancelled (exit code $setup_exit)."
    err "Re-run with: cd $INSTALL_DIR && ./setup.sh"
    exit "$setup_exit"
fi
