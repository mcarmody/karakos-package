#!/bin/bash
# Shim (ANDURIL 4.1.4): body moved to bin/lib/hook-install.sh (also reachable as install-git-hooks.sh --scope workspace).
# Follow links to this script (a git hook, ~/.local/bin) one at a time, stopping before one that
# leads into the engine (a tree holding EXPORT.json): the household's neighbours are not there.
self=$0
while [ -L "$self" ]; do
  to=$(readlink "$self")
  case $to in /*) ;; *) to=$(dirname "$self")/$to ;; esac
  at=$(CDPATH= cd -P "$(dirname "$to")" && pwd) || break
  while [ "$at" != / ] && [ ! -e "$at/EXPORT.json" ]; do at=$(dirname "$at"); done
  [ "$at" = / ] || break
  self=$to
done
. "$(CDPATH= cd -P "$(dirname "$self")" && pwd)/lib/hook-install.sh" && hook_install_workspace_guard "$@"
