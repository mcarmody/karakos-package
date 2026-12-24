#!/bin/bash
# Shim (ANDURIL 4.1.4): body moved to bin/lib/hook-install.sh (also reachable as install-git-hooks.sh --scope workspace).
. "$(dirname "$(readlink -f "$0")")/lib/hook-install.sh" && hook_install_workspace_guard "$@"
