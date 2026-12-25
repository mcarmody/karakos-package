#!/usr/bin/env bash
# Shim (ANDURIL consolidation, 2026-09-30): forwards to karakos-log.sh heartbeat-end.
# Name kept: HEARTBEAT.md and bin/lib/drift_rules.py (R22) call/match it.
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
exec "$(CDPATH= cd -P "$(dirname "$self")" && pwd)/karakos-log.sh" heartbeat-end "$@"
