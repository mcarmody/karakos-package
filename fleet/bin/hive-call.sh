#!/usr/bin/env bash
# hive-call.sh — ARISTAEUS A1: ask another hive leg a question and get the
# answer back, or a named reason it didn't happen (busy, paused, AWAY,
# timed_out, depth, invalid_target). Never hangs past --timeout.
#
# Thin wrapper over lib/hive_call.py — see that module for the wire format,
# the transport split (sqlite on prime / broker HTTP elsewhere), and the
# depth cap. specs/2026-09-02-aristaeus-hive-architecture.md, "A1. Hive
# calls".
#
# Usage:
#   bin/hive-call.sh --to amos-deck "what is ~/.karakos/state/nostos-reach"
#   bin/hive-call.sh --to amos-deck --file /tmp/question.md
#   bin/hive-call.sh --to amos-deck --timeout 30 --stdin <question.txt
#
# --file/--stdin exist for the same reason poke-hive.sh's do (Mnemosyne
# friction-proposals-2026-08-28 P-1): prose in argv is live shell syntax.
# --from defaults to $HIVE_IDENTITY, else "amos" — set it explicitly from a
# non-primary leg.

set -euo pipefail

# Follow links to this script (a git hook, ~/.local/bin) one at a time, stopping before one that
# leads into the engine (a tree holding EXPORT.json): the household's neighbours are not there.
self=${BASH_SOURCE[0]}
while [ -L "$self" ]; do
  to=$(readlink "$self")
  case $to in /*) ;; *) to=$(dirname "$self")/$to ;; esac
  at=$(CDPATH= cd -P "$(dirname "$to")" && pwd) || break
  while [ "$at" != / ] && [ ! -e "$at/EXPORT.json" ]; do at=$(dirname "$at"); done
  [ "$at" = / ] || break
  self=$to
done
WORKSPACE_ROOT="$(CDPATH= cd -P "$(dirname "$self")/.." && pwd)"

TO=""
FROM="${HIVE_IDENTITY:-}"
TIMEOUT=60
QUESTION_FILE=""
QUESTION_STDIN=0

usage() {
    echo "Usage: hive-call.sh --to <agent> [--from <agent>] [--timeout <secs>] QUESTION"
    echo "       hive-call.sh --to <agent> [--from <agent>] [--timeout <secs>] --file <path>"
    echo "       hive-call.sh --to <agent> [--from <agent>] [--timeout <secs>] --stdin"
    echo "Returns the answer text, or 'unanswered: <reason>' on stdout — never raises,"
    echo "never hangs past --timeout."
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --to)      TO="$2"; shift 2 ;;
        --from)    FROM="$2"; shift 2 ;;
        --timeout) TIMEOUT="$2"; shift 2 ;;
        --file)    QUESTION_FILE="$2"; shift 2 ;;
        --stdin)   QUESTION_STDIN=1; shift ;;
        --help|-h) usage; exit 0 ;;
        *) break ;;
    esac
done

if [[ -n "$QUESTION_FILE" ]]; then
    [[ -r "$QUESTION_FILE" ]] || { echo "Error: --file not readable: $QUESTION_FILE" >&2; exit 1; }
    QUESTION="$(cat "$QUESTION_FILE")"
elif [[ "$QUESTION_STDIN" -eq 1 ]]; then
    QUESTION="$(cat)"
else
    QUESTION="$*"
fi

if [[ -z "$TO" || -z "$QUESTION" ]]; then
    usage >&2
    exit 1
fi

ARGS=(--to "$TO" --timeout "$TIMEOUT")
[[ -n "$FROM" ]] && ARGS+=(--from "$FROM")

exec python3 "$WORKSPACE_ROOT/lib/hive_call.py" "${ARGS[@]}" --question "$QUESTION"
