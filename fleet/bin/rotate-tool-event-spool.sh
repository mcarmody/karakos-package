#!/bin/bash
# rotate-tool-event-spool.sh — copy the live tool-event interstitial spool
# out of tmpfs into a durable, compressed, retention-pruned log.
#
# specs/2026-09-19-persist-scratch-interstitials-thinking.md decision #1:
# pre_tool_use.py spools each agent's `-# :gear:` interstitial lines to
# ${XDG_RUNTIME_DIR:-/tmp}/pty-supervisor-<agent>-tool-events.jsonl for the
# supervisor's live tail — that tmpfs path is gone on reboot and was never
# durable. Rather than redirect the live spool (which risks the supervisor's
# hot tail-read path), this copies it out on a schedule and truncates the
# source in place afterward — copytruncate semantics, same as
# bin/rotate-logs.sh / logrotate elsewhere in this workspace: pre_tool_use.py
# holds the file open and keeps writing to the same inode after a truncate,
# so nothing is lost or torn mid-write.
#
# Runs hourly on BOTH hosts (Pi + desktop) because the spool is a per-host
# tmpfs path, not synced — a single-host cron here would leave the other
# host's spool growing unbounded forever, the same failure class as the
# morning-report-inserts incident (CLAUDE.md, TARTARUS section).
#
# Retention: 14 days (spec's proposed default, tunable here).

set -u
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"
SPOOL_DIR="${XDG_RUNTIME_DIR:-/tmp}"
OUT_ROOT="$KARAKOS_HOME/logs/tool-events"
RETENTION_DAYS=14

shopt -s nullglob
spools=("$SPOOL_DIR"/pty-supervisor-*-tool-events.jsonl)
shopt -u nullglob

now_stamp="$(date +%Y-%m-%d-%H)"

for spool in "${spools[@]}"; do
    base="$(basename "$spool")"
    # pty-supervisor-<agent>-tool-events.jsonl -> <agent>
    agent="${base#pty-supervisor-}"
    agent="${agent%-tool-events.jsonl}"

    [ -s "$spool" ] || continue

    out_dir="$OUT_ROOT/$agent"
    mkdir -p "$out_dir"
    out_file="$out_dir/${now_stamp}.jsonl.gz"

    tmp_file="$(mktemp "${out_file}.XXXXXX")"
    if gzip -c "$spool" > "$tmp_file" && cat "$tmp_file" >> "$out_file"; then
        rm -f "$tmp_file"
        # copytruncate: truncate in place so the writer's open fd (same
        # inode) keeps appending safely; do not unlink/recreate the file.
        : > "$spool"
    else
        rm -f "$tmp_file"
        echo "rotate-tool-event-spool: gzip failed for $spool" >&2
    fi
done

# Prune anything past retention, per agent dir.
if [ -d "$OUT_ROOT" ]; then
    find "$OUT_ROOT" -mindepth 2 -maxdepth 2 -type f -name '*.jsonl.gz' -mtime "+$RETENTION_DAYS" -delete
fi
