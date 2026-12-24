#!/usr/bin/env bash
# inbox-retention-prune.sh — inbox retention and archiving (three modes).
#
#   inbox-retention-prune.sh [--dry-run]
#       Delete inbox files older than 60 days (the default mode).
#       inbox/ is gitignored runtime data; this
#       enforces the 60-day retention policy across all agent inboxes.
#       Regular files only — directory structure is preserved so relays can
#       keep writing without recreating paths.
#
#   inbox-retention-prune.sh --archive-days N [--dry-run]
#       Delete files in the inbox ARCHIVE directories older than N days
#       (was prune-inbox-archives.sh; nightly uses N=7).
#       Prefers the YYYY-MM-DD filename prefix (archive moves reset mtime), but
#       falls back to mtime for un-prefixed files so legacy completion markers
#       also trim. Run after mnemosyne consolidation (3am).
#
#   inbox-retention-prune.sh --archive [--agent NAME] [--dry-run] <file>... | --all
#       Move processed inbox files into the archive (was inbox-archive.sh).
#       A path anywhere under inbox/<agent>/ routes to that agent's archive;
#       --agent sets the default for bare filenames and for --all (default
#       amos). Archive dirs are gitignored on purpose: the lasting record of a
#       brief is the mnemosyne consolidation ledger, not this directory.
#
# Merged 2026-09-30 (ANDURIL 4.1.3); the old names are gone, their only caller
# was cc-nightly-hygiene.sh.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"
INBOX_DIR="$KARAKOS_HOME/inbox"
INBOX_ROOT="$INBOX_DIR"
LOG_FILE="$KARAKOS_HOME/state/inbox-retention.log"
RETENTION_DAYS=60

usage() { sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//' | sed '$d'; }

MODE=retention
ARCHIVE_DAYS=""
DRY=0
AGENT=amos
args=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --dry-run) DRY=1; shift ;;
        --archive-days)
            ARCHIVE_DAYS="${2:?--archive-days needs a number}"
            [[ "$ARCHIVE_DAYS" =~ ^[0-9]+$ ]] || { echo "--archive-days needs a non-negative integer" >&2; exit 2; }
            MODE=archive-prune; shift 2 ;;
        --archive) MODE=archive-move; shift ;;
        --agent) AGENT="${2:?--agent needs a name}"; shift 2 ;;
        *) args+=("$1"); shift ;;
    esac
done
set -- "${args[@]+"${args[@]}"}"

# ---------------------------------------------------------------- archive-prune
prune_archives() {
    local keep_days="$1" cutoff total=0 dir f fname file_date
    cutoff=$(date -d "-${keep_days} days" +%Y-%m-%d)

    # inbox/mnemosyne/archive is DELIBERATELY excluded (P-L, Mnemosyne #bellboard
    # 2026-09-18): bin/invoke-mnemosyne.sh now uses that directory as the ledger
    # that makes brief injection idempotent — a from-desktop/ file already present
    # in archive/ with identical content is skipped rather than re-injected into
    # every agent job. Pruning it would silently resume re-injection of every
    # brief older than the retention window, and it would look exactly like the
    # fix had simply stopped working. Do not add it here without also changing
    # how invoke-mnemosyne.sh detects an already-seen brief.
    local ARCHIVE_DIRS=(
        "${INBOX_DIR}/amos/archive"
        "${INBOX_DIR}/cc"
        "${INBOX_DIR}/herald"
        "${INBOX_DIR}/herald/archive"
        "${INBOX_DIR}/nakir/archive"
        "${INBOX_DIR}/kothar/archive"
        "${INBOX_DIR}/savras/archive"
    )
    for dir in "${ARCHIVE_DIRS[@]}"; do
        [ -d "$dir" ] || continue
        for f in "$dir"/*.md; do
            [ -f "$f" ] || continue
            fname=$(basename "$f")
            # Extract date from filename (2026-02-25-herald-0030.md -> 2026-02-25)
            file_date=$(echo "$fname" | grep -oP '^\d{4}-\d{2}-\d{2}' || true)
            if [ -z "$file_date" ]; then
                file_date=$(date -r "$f" +%Y-%m-%d)   # no date prefix: mtime
            fi
            if [[ "$file_date" < "$cutoff" ]]; then
                if [ "$DRY" -eq 1 ]; then echo "would delete: $f"; else rm "$f"; fi
                total=$((total + 1))
            fi
        done
    done
    if [ "$total" -gt 0 ]; then
        if [ "$DRY" -eq 1 ]; then echo "Would prune $total archived inbox files dated before ${cutoff}"
        else echo "Pruned $total archived inbox files dated before ${cutoff}"; fi
    else
        echo "Nothing to prune"
    fi
}

# ----------------------------------------------------------------- archive-move
archive_one() {
    # File into the archive of whichever agent's inbox the path actually lives
    # in, so archiving a path you were handed cannot silently land under the
    # wrong agent. Both sides are resolved first: a relative path, or one
    # reached through a symlink, does not string-match INBOX_ROOT and would
    # fall back to the default agent without a word.
    local f="$1" owner="$AGENT" rel dest real root
    real=$(realpath -m -- "$f")
    root=$(realpath -m -- "$INBOX_ROOT")
    rel="${real#"$root"/}"
    if [[ "$rel" != "$real" && "$rel" == */* ]]; then
        owner="${rel%%/*}"
    fi
    dest="$INBOX_ROOT/$owner/archive"
    if [ "$DRY" -eq 1 ]; then echo "would archive: $(basename "$f") -> inbox/$owner/archive/"; return 0; fi
    mkdir -p "$dest"
    mv "$f" "$dest/"
    echo "Archived: $(basename "$f") -> inbox/$owner/archive/"
}

archive_move() {
    if [[ ! -d "$INBOX_ROOT/$AGENT" ]]; then
        echo "No such inbox: $INBOX_ROOT/$AGENT" >&2
        exit 1
    fi
    if [[ "${1:-}" == "--all" ]]; then
        shopt -s nullglob
        local files=("$INBOX_ROOT/$AGENT"/*.md) f
        if [[ ${#files[@]} -eq 0 ]]; then
            echo "No files to archive in inbox/$AGENT/"
            exit 0
        fi
        for f in "${files[@]}"; do archive_one "$f"; done
        echo "Archived ${#files[@]} file(s)"
    elif [[ $# -eq 0 ]]; then
        echo "Usage: inbox-retention-prune.sh --archive [--agent NAME] <file>... | --all" >&2
        exit 1
    else
        local missing=0 f
        for f in "$@"; do
            if [[ -f "$f" ]]; then
                archive_one "$f"
            elif [[ -f "$INBOX_ROOT/$AGENT/$f" ]]; then
                archive_one "$INBOX_ROOT/$AGENT/$f"
            else
                echo "Not found: $f" >&2
                missing=1
            fi
        done
        # Exit non-zero when a named file was never archived. Returning 0 here
        # let a caller's `&&` chain treat a typo'd filename as a completed archive.
        exit "$missing"
    fi
}

# -------------------------------------------------------------------- retention
retention_prune() {
    mkdir -p "$(dirname "$LOG_FILE")"
    if [ ! -d "$INBOX_DIR" ]; then
        echo "$(date -u +'%Y-%m-%dT%H:%M:%SZ') WARN inbox dir missing: $INBOX_DIR" >> "$LOG_FILE"
        exit 0
    fi
    # Count candidates first (for logging), then delete. The archive-prune mode
    # and flush-deferred-pokes.sh delete from this same tree concurrently (all
    # cron-scheduled over 03:30), so find can hit ENOENT mid-traversal — that
    # must not abort via set -e / pipefail.
    local COUNT TS
    # inbox/mnemosyne/archive is skipped for the same reason prune_archives
    # skips it: it is the ledger bin/lib/persona-job.sh reads to avoid
    # re-injecting a brief the desktop mirror restores. mv and rsync -a keep
    # the brief's original mtime, so a 60-day sweep deleted P-J's ledger copy
    # (2026-11-23 01:03, the night after it was archived) and the 2026-11-29
    # patterns run got the brief again.
    local LEDGER="$INBOX_DIR/mnemosyne/archive"
    COUNT=$( { find "$INBOX_DIR" -path "$LEDGER" -prune -o -type f -mtime +$RETENTION_DAYS -print 2>/dev/null || true; } | wc -l)
    TS=$(date -u +'%Y-%m-%dT%H:%M:%SZ')
    if [ "$DRY" -eq 1 ]; then
        echo "would prune $COUNT files older than ${RETENTION_DAYS}d from inbox/"
        return 0
    fi
    if [ "$COUNT" -eq 0 ]; then
        echo "$TS INFO no files older than ${RETENTION_DAYS}d" >> "$LOG_FILE"
        exit 0
    fi
    # -exec, not -delete: -delete implies -depth, which disables -prune.
    find "$INBOX_DIR" -path "$LEDGER" -prune -o -type f -mtime +$RETENTION_DAYS -exec rm -f -- {} + 2>/dev/null || true
    echo "$TS INFO pruned $COUNT files older than ${RETENTION_DAYS}d from inbox/" >> "$LOG_FILE"
}

case "$MODE" in
    retention)     retention_prune ;;
    archive-prune) prune_archives "$ARCHIVE_DAYS" ;;
    archive-move)  archive_move "$@" ;;
esac
