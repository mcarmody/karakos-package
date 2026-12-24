#!/usr/bin/env bash
# Take an answers file for setup on stdin. Runs inside the virtual machine as
# the karakos user.
#   (no option)      save it, so the setup page or the terminal setup starts from it
#   --install        save it and install at once, without questions
#   --only-if-none   keep the answers that are already there
set -euo pipefail

APP_DIR="${KARAKOS_APP_DIR:-${HOME}/karakos}"
CONF_DIR="${HOME}/.config/karakos-setup"
INSTALL=0
KEEP=0
for arg in "$@"; do
    case "$arg" in
        --install)      INSTALL=1 ;;
        --only-if-none) KEEP=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$INSTALL" = 1 ] && systemctl --user is-active --quiet karakos-agent-server.service; then
    cat > /dev/null
    echo "Karakos is set up already. The answers file was not used."
    exit 0
fi

umask 077
mkdir -p "$CONF_DIR"
if [ "$KEEP" = 1 ] && [ -s "${CONF_DIR}/answers.json" ]; then
    cat > /dev/null
    exit 0
fi
cat > "${CONF_DIR}/answers.json"

if [ "$INSTALL" = 0 ]; then
    # The setup page reads the file only when it starts.
    systemctl --user try-restart karakos-setup.service || true
    exit 0
fi

systemctl --user stop karakos-setup.service || true
export WORKSPACE_ROOT="$APP_DIR" KARAKOS_HOME="$APP_DIR"
export PATH="${APP_DIR}/.venv/bin:/usr/local/bin:/usr/bin:/bin"
cd "$APP_DIR"
if ./setup.sh --native --answers "${CONF_DIR}/answers.json" < /dev/null; then
    exit 0
fi
# The setup page can take over from here, with the same answers.
[ -f config/.env ] || systemctl --user start karakos-setup.service || true
exit 1
