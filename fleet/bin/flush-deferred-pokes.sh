#!/usr/bin/env bash
# flush-deferred-pokes.sh — Re-fire deferred pokes left by poke-amos.sh.
#
# As of 2026-06-17 the active-conversation gate is gone: poke-amos.sh enqueues
# unconditionally, so deferred files now come ONLY from the server-down
# spool-and-retry path. This flusher re-fires any non-stale deferral on its next
# run, regardless of the principal activity — the agent-server queue handles serialization
# once the server is back.
#
# Files older than MAX_AGE_HOURS are aged-out without firing (assumed already
# actioned via agent heartbeat walk).
#
# Cron: */5 * * * * (5-min cadence).

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="${WORKSPACE:-$KARAKOS_HOME}"
POKE_AMOS="$WORKSPACE/bin/poke-amos.sh"
MAX_AGE_HOURS="${FLUSH_MAX_AGE_HOURS:-24}"
PROCESSED_RETENTION_DAYS="${PROCESSED_RETENTION_DAYS:-7}"
LOG="${WORKSPACE:-$KARAKOS_HOME}/logs/flush-deferred-pokes.log"

mkdir -p "$(dirname "$LOG")"

log() {
    echo "$(date -Iseconds) $*" >> "$LOG"
}

fired=0
skipped_stale=0
pruned=0
errors=0

shopt -s nullglob

for deferred_dir in "$WORKSPACE"/inbox/*/deferred-pokes; do
    [[ -d "$deferred_dir" ]] || continue
    agent=$(basename "$(dirname "$deferred_dir")")

    for file in "$deferred_dir"/*.md; do
        base=$(basename "$file")
        # Skip already-processed
        [[ "$base" == processed-* ]] && continue

        # Stale-age check, against the ORIGINAL deferral time in the body, not
        # the file's mtime.
        #
        # 2026-09-05: a failed re-fire makes poke-amos.sh spool a *new* file with
        # a *new* timestamp, so the mtime resets every five minutes and this
        # check could never fire. An Argus research report deferred on 08-29
        # (agent-server 500) bounced roughly two thousand times over seven days:
        # never delivered, never stale, never reported. It escaped only because
        # HESTIA changed the delivery path on 09-05. Proof is in this log — the
        # 21:32 cycle fired file=...-212701-... and spooled ...-213201-... in the
        # same second.
        deferred_at=$(sed -n 's/^- \*\*Deferred at:\*\* \(.*\)$/\1/p' "$file" | head -1)
        age_h=""
        if [[ -n "$deferred_at" ]]; then
            d_epoch=$(date -d "$deferred_at" +%s 2>/dev/null || echo "")
            [[ -n "$d_epoch" ]] && age_h=$(( ( $(date +%s) - d_epoch ) / 3600 ))
        fi
        if [[ -z "$age_h" ]]; then
            # No parseable header: fall back to mtime, the old behaviour.
            [[ -n "$(find "$file" -mmin "+$((MAX_AGE_HOURS * 60))" -print 2>/dev/null)" ]] && age_h=$((MAX_AGE_HOURS + 1))
        fi
        if [[ -n "$age_h" && "$age_h" -gt "$MAX_AGE_HOURS" ]]; then
            # Read the source BEFORE moving, or the alarm reports an empty one.
            stale_source=$(sed -n 's/^- \*\*Source:\*\* \(.*\)$/\1/p' "$file" | head -1)
            mv "$file" "$deferred_dir/processed-stale-$base"
            # mv keeps the original mtime; without this the prune below (same run)
            # deletes the file the alarm names as "Saved at" if it was spooled
            # more than PROCESSED_RETENTION_DAYS ago. Restart the retention clock.
            touch "$deferred_dir/processed-stale-$base"
            log "stale agent=$agent file=$base age=${age_h}h > ${MAX_AGE_HOURS}h — ALARMING, not dropping silently"
            # Dropping a message someone's work depended on is not a routine
            # prune. Say so, once, with the body attached.
            {
                echo "DEFERRED POKE GIVING UP after ${age_h}h — this notification never reached anyone."
                echo "Agent: $agent. Source: $stale_source. First deferred: $deferred_at."
                echo "Saved at: $deferred_dir/processed-stale-$base"
                echo "Original message follows; decide whether it still needs acting on."
                echo
                awk 'flag{print} /^## Message$/{flag=1}' "$deferred_dir/processed-stale-$base"
            } > "$deferred_dir/.alarm-$base"
            "$WORKSPACE/bin/discord-notify.sh" admin --file "$deferred_dir/.alarm-$base" >>"$LOG" 2>&1 || true
            rm -f "$deferred_dir/.alarm-$base"
            skipped_stale=$((skipped_stale+1))
            continue
        fi

        # Parse file
        source=$(sed -n 's/^- \*\*Source:\*\* \(.*\)$/\1/p' "$file" | head -1)
        channel=$(sed -n 's/^- \*\*Reply channel:\*\* \(.*\)$/\1/p' "$file" | head -1)
        ask_id=$(sed -n 's/^- \*\*Ask-Id:\*\* \(.*\)$/\1/p' "$file" | head -1)
        erech_commitment=$(sed -n 's/^- \*\*Erech-Commitment:\*\* \(.*\)$/\1/p' "$file" | head -1)
        # Message body: everything after "## Message" + blank line, trim trailing blanks
        message=$(awk 'flag{print} /^## Message$/{flag=1}' "$file" | sed '1{/^$/d;}' | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}')

        if [[ -z "$source" || -z "$channel" || -z "$message" ]]; then
            # Move it aside rather than leaving it to be re-parsed forever. A file
            # that fails to parse now will fail identically on every subsequent
            # run, so retrying it buys nothing and costs a log line per file per
            # cycle until the 24h stale-out finally clears it. On 2026-08-07 a
            # burst of 61 zero-byte spool files (written at 07:00:17-07:00:36
            # while the box had no network) produced errors=61 on every 5-minute
            # flush. Renaming preserves the file for inspection; only the churn
            # stops.
            mv "$file" "$deferred_dir/processed-invalid-$base"
            log "parse-error agent=$agent file=$base source='$source' channel='$channel' msg_len=${#message} — moved aside"
            errors=$((errors+1))
            continue
        fi

        # Re-fire (server-down spool retry; the agent-server queue serializes)
        record_args=()
        [[ -n "$ask_id" ]] && record_args+=(--ask-id "$ask_id")
        [[ -n "$erech_commitment" ]] && record_args+=(--erech-commitment "$erech_commitment")
        if "$POKE_AMOS" --agent "$agent" --source "$source" --reply-channel "$channel" ${record_args[@]+"${record_args[@]}"} "$message" >> "$LOG" 2>&1; then
            mv "$file" "$deferred_dir/processed-$base"
            log "fired agent=$agent source=$source channel=$channel file=$base"
            fired=$((fired+1))
        else
            log "fire-failed agent=$agent file=$base"
            errors=$((errors+1))
        fi
    done
done

# Prune processed files older than PROCESSED_RETENTION_DAYS — log file at
# logs/flush-deferred-pokes.log is the durable audit trail.
for deferred_dir in "$WORKSPACE"/inbox/*/deferred-pokes; do
    [[ -d "$deferred_dir" ]] || continue
    while IFS= read -r -d '' f; do
        rm -f "$f" && pruned=$((pruned+1))
    done < <(find "$deferred_dir" -maxdepth 1 -name 'processed-*.md' -mtime "+$PROCESSED_RETENTION_DAYS" -print0 2>/dev/null)
done

log "summary fired=$fired skipped_stale=$skipped_stale pruned=$pruned errors=$errors"
