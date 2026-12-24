#!/bin/bash
# archive-thinking-transcripts.sh — bound the live size of Claude Code's own
# per-session transcript tree without touching its read path or deciding
# centralization.
#
# specs/2026-09-19-persist-scratch-interstitials-thinking.md decision #2:
# the full thinking-block record already lives in
# ~/.claude/projects/<cwd>/*.jsonl and recapturing it elsewhere is pure
# waste; centralizing it off-host is explicitly the principal's call, not decided
# here. What this script does instead: gzip and move any transcript file
# whose session ended more than ARCHIVE_AFTER_DAYS days ago into a sibling
# "<project-dir>-archive/" subtree, in the same parent directory. Claude
# Code only ever reads the current session's live file, so this never
# touches its read path. Nothing here is ever deleted afterward -- unlike
# the interstitial spool (14d) and scratch/ (7d) retention windows in the
# same spec, this step has no prune tier; the archive only grows, compactly
# (gzipped), until the principal decides whether/where it centralizes.
#
# Runs weekly, per host (per-host tree, same as the interstitial spool --
# not synced, so a single-host cron would leave the other host's tree
# growing unbounded, the same failure class CLAUDE.md's TARTARUS section
# documents for the morning-report-inserts incident).
#
# --dry-run: print what would be archived (path, age, size) without moving
# or writing anything. Always run this before the first real prune against
# live data.

set -u

PROJECTS_DIR="${CLAUDE_PROJECTS_DIR:-$HOME/.claude/projects}"
ARCHIVE_AFTER_DAYS="${ARCHIVE_AFTER_DAYS:-30}"
DRY_RUN=0

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        *) echo "archive-thinking-transcripts: unknown arg: $arg" >&2; exit 2 ;;
    esac
done

[ -d "$PROJECTS_DIR" ] || { echo "archive-thinking-transcripts: no such dir: $PROJECTS_DIR" >&2; exit 1; }

total_bytes=0
count=0

while IFS= read -r -d '' jsonl; do
    project_dir="$(dirname "$jsonl")"
    base="$(basename "$jsonl")"
    parent="$(dirname "$project_dir")"
    project_name="$(basename "$project_dir")"
    archive_dir="$parent/${project_name}-archive"
    out_file="$archive_dir/${base}.gz"

    size="$(stat -c '%s' "$jsonl" 2>/dev/null || echo 0)"
    total_bytes=$((total_bytes + size))
    count=$((count + 1))

    if [ "$DRY_RUN" -eq 1 ]; then
        age_days=$(( ( $(date +%s) - $(stat -c '%Y' "$jsonl") ) / 86400 ))
        printf 'would archive: %s (%dd old, %d bytes) -> %s\n' "$jsonl" "$age_days" "$size" "$out_file"
        continue
    fi

    if [ -e "$out_file" ]; then
        echo "archive-thinking-transcripts: skipping $jsonl, $out_file already exists" >&2
        continue
    fi

    mkdir -p "$archive_dir"
    tmp_file="$(mktemp "${out_file}.XXXXXX")"
    if gzip -c "$jsonl" > "$tmp_file"; then
        mv "$tmp_file" "$out_file"
        rm -f "$jsonl"
    else
        rm -f "$tmp_file"
        echo "archive-thinking-transcripts: gzip failed for $jsonl" >&2
    fi
done < <(find "$PROJECTS_DIR" -mindepth 2 -maxdepth 2 -type f -name '*.jsonl' -mtime "+$ARCHIVE_AFTER_DAYS" -print0)

if [ "$DRY_RUN" -eq 1 ]; then
    echo "archive-thinking-transcripts: dry-run, $count file(s), $total_bytes bytes total, nothing written"
else
    echo "archive-thinking-transcripts: archived $count file(s), $total_bytes bytes total"
fi
