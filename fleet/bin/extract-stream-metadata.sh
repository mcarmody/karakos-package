#!/bin/bash
# Reads Claude CLI stream-json from stdin, extracts result event metadata to a
# file, and (optionally) enforces a running cost ceiling mid-build.
#
# Usage: claude ... --output-format stream-json | extract-stream-metadata.sh <meta.json> [queue_id] [ceiling_usd]
#
# The result event has this structure:
#   {"type": "result", "session_id": "...", "duration_ms": 450000,
#    "total_cost_usd": 1.12, "usage": {"input_tokens": 45000, "output_tokens": 8200}, ...}
#
# Output file contains extracted fields as JSON.
#
# ── Cost ceiling (specs/2026-08-31-desktop-build-pipeline-parity-plan.md gap 7)
#
# Cost monitoring only has to be roughly right: an estimate is better than
# nothing. Before this, neither the Pi path nor the desktop path capped spend
# on a single build_queue row: the only backstops were wall-clock timeout and
# --max-turns, so a model that burned tokens without looping ran to completion
# no matter the bill.
#
# This is the right place for it: this filter already sits in the stdout pipe of
# EVERY invoke-* script, on both hosts, and sees every event as it streams. The
# earlier claim (in the parity plan, now corrected) that per-turn cost data did
# not exist was wrong — verified against a live stream 2026-08-31: `assistant`
# events carry a per-turn `usage` object with input_tokens, output_tokens,
# cache_creation_input_tokens and cache_read_input_tokens. Accumulating those
# gives a running estimate without waiting for the terminal `result` event.
#
# On breach it calls build_queue.cancel(), which since today reliably stops the
# work on BOTH hosts (SIGTERM to the wrapper tree locally; systemd scope kill +
# pid-file signal over ssh for an exec_host row, with salvage-commit-and-push of
# unsaved work first). Reusing that path rather than inventing a second kill.
#
# The price table below is an ESTIMATE, deliberately. It is a safety net, not
# an invoice — being off by a factor changes when the net catches a runaway, not
# whether spend is tracked (the terminal result event's own total_cost_usd stays
# the source of truth for actual billing, and is what gets recorded). To keep the
# estimate honest over time, the final log line prints estimated vs actual so
# drift is visible rather than silent; if they diverge badly, update these rates.
# Rates are USD per million tokens.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

METADATA_FILE="${1:?Usage: extract-stream-metadata.sh <output-file> [queue_id] [ceiling_usd]}"
QUEUE_ID="${2:-}"
# No ceiling unless a queue_id is given to act on. Default is generous on
# purpose: large builds are legitimate, so a low cap would kill real work.
# This is a runaway catcher, not a budget.
CEILING_USD="${3:-${BUILD_COST_CEILING_USD:-75}}"

WORKSPACE="${WORKSPACE:-$KARAKOS_HOME}"
LIVE_FILE="${METADATA_FILE%.json}.live.json"
LOG_FILE="${WORKSPACE:-$KARAKOS_HOME}/logs/build-cost-ceiling.log"
mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true

_log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S %Z')] ${QUEUE_ID:-no-queue-id} $*" >> "$LOG_FILE" 2>/dev/null || true
    echo "[cost-ceiling] $*" >&2 2>/dev/null || true
}

# Micro-dollars per million tokens, as integers — bash has no float arithmetic
# and this needs none. Defaults are Sonnet's; the `system` init event names the
# actual model and re-points these below.
RATE_IN=3000000
RATE_OUT=15000000
RATE_CACHE_READ=300000
RATE_CACHE_WRITE=3750000

_set_rates_for_model() {
    case "$1" in
        *neon*)           RATE_IN=3000000; RATE_OUT=15000000; RATE_CACHE_READ=150000; RATE_CACHE_WRITE=0 ;;
        *argon*)          RATE_IN=2000000; RATE_OUT=12000000; RATE_CACHE_READ=200000; RATE_CACHE_WRITE=0 ;;
        *flash*|*gemini*) RATE_IN=500000;  RATE_OUT=3000000;  RATE_CACHE_READ=50000;  RATE_CACHE_WRITE=0 ;;
        *opus*)   RATE_IN=15000000; RATE_OUT=75000000; RATE_CACHE_READ=1500000; RATE_CACHE_WRITE=18750000 ;;
        *haiku*)  RATE_IN=1000000;  RATE_OUT=5000000;  RATE_CACHE_READ=100000;  RATE_CACHE_WRITE=1250000 ;;
        *)        RATE_IN=3000000;  RATE_OUT=15000000; RATE_CACHE_READ=300000;  RATE_CACHE_WRITE=3750000 ;;
    esac
}

# Ceiling in micro-dollars. printf handles the decimal-to-integer conversion so
# a "12.50" argument works; a malformed value disables enforcement rather than
# silently becoming 0 (which would kill every build on its first turn).
CEILING_MICROS=$(printf '%.0f' "$(echo "$CEILING_USD" | awk '{print $1 * 1000000}')" 2>/dev/null || echo "")
case "$CEILING_MICROS" in
    ''|*[!0-9]*) CEILING_MICROS=0; [ -n "$QUEUE_ID" ] && _log "WARNING: unparseable ceiling '$CEILING_USD' — enforcement disabled" ;;
esac

TOT_IN=0; TOT_OUT=0; TOT_CR=0; TOT_CW=0
EST_MICROS=0
BREACHED=false
WARNED_50=false
WARNED_80=false
MODEL="unknown"

_recompute() {
    EST_MICROS=$(( TOT_IN * RATE_IN / 1000000 \
                 + TOT_OUT * RATE_OUT / 1000000 \
                 + TOT_CR * RATE_CACHE_READ / 1000000 \
                 + TOT_CW * RATE_CACHE_WRITE / 1000000 ))
}

_write_live() {
    printf '{"queue_id":"%s","model":"%s","input_tokens":%d,"output_tokens":%d,"cache_read_tokens":%d,"cache_write_tokens":%d,"estimated_cost_usd":%d.%06d,"ceiling_usd":"%s","breached":%s}\n' \
        "$QUEUE_ID" "$MODEL" "$TOT_IN" "$TOT_OUT" "$TOT_CR" "$TOT_CW" \
        $(( EST_MICROS / 1000000 )) $(( EST_MICROS % 1000000 )) \
        "$CEILING_USD" "$BREACHED" > "$LIVE_FILE" 2>/dev/null || true
}

_enforce() {
    [ "$BREACHED" = "true" ] && return 0
    [ -z "$QUEUE_ID" ] && return 0
    [ "$CEILING_MICROS" -le 0 ] && return 0

    if [ "$WARNED_50" = "false" ] && [ "$EST_MICROS" -ge $(( CEILING_MICROS / 2 )) ]; then
        WARNED_50=true
        _log "50% of \$$CEILING_USD ceiling (est \$$(( EST_MICROS / 1000000 )).$(printf '%02d' $(( (EST_MICROS % 1000000) / 10000 ))))"
    fi
    if [ "$WARNED_80" = "false" ] && [ "$EST_MICROS" -ge $(( CEILING_MICROS * 4 / 5 )) ]; then
        WARNED_80=true
        _log "80% of \$$CEILING_USD ceiling (est \$$(( EST_MICROS / 1000000 )).$(printf '%02d' $(( (EST_MICROS % 1000000) / 10000 ))))"
    fi
    [ "$EST_MICROS" -lt "$CEILING_MICROS" ] && return 0

    BREACHED=true
    # Write the record BEFORE cancelling: cancel() SIGTERMs the wrapper and its
    # descendants, which includes this filter, so anything written after the
    # call may never land.
    _write_live
    _log "BREACH: estimated \$$(( EST_MICROS / 1000000 )).$(printf '%02d' $(( (EST_MICROS % 1000000) / 10000 ))) >= ceiling \$$CEILING_USD — cancelling $QUEUE_ID"
    python3 - "$QUEUE_ID" "$CEILING_USD" <<'PY' >> "$LOG_FILE" 2>&1 || true
import sys
import os
sys.path.insert(0, os.environ["KARAKOS_CORE"] + "/lib")
import build_queue
qid, ceiling = sys.argv[1], sys.argv[2]
r = build_queue.cancel(qid, reason=f"cost ceiling ${ceiling} exceeded (estimated, mid-build)")
print("  cancel result:", r.get("terminate"))
PY
}

while IFS= read -r line; do
    # One jq call per line pulling everything needed, rather than one per field.
    parsed=$(printf '%s' "$line" | jq -r '
        (.type // "?") as $t
        | (.message.usage // .usage // {}) as $u
        | [$t,
           (.model // .message.model // ""),
           ($u.input_tokens // 0),
           ($u.output_tokens // 0),
           ($u.cache_read_input_tokens // 0),
           ($u.cache_creation_input_tokens // 0)]
        | @tsv' 2>/dev/null) || continue
    [ -z "$parsed" ] && continue
    IFS=$'\t' read -r ev evmodel u_in u_out u_cr u_cw <<< "$parsed"

    if [ "$ev" = "system" ] && [ -n "$evmodel" ] && [ "$MODEL" = "unknown" ]; then
        MODEL="$evmodel"
        _set_rates_for_model "$MODEL"
    fi

    if [ "$ev" = "assistant" ]; then
        TOT_IN=$(( TOT_IN + ${u_in:-0} ))
        TOT_OUT=$(( TOT_OUT + ${u_out:-0} ))
        TOT_CR=$(( TOT_CR + ${u_cr:-0} ))
        TOT_CW=$(( TOT_CW + ${u_cw:-0} ))
        _recompute
        _write_live
        _enforce
    fi

    if [ "$ev" = "result" ]; then
        # model: the tracked $MODEL from the stream's own `system` init event,
        # or null if that event never arrived. effort: not present anywhere in
        # the stream — the caller passes its resolved effort (if any) via
        # BUILD_EFFORT so it lands in the same metadata file rather than
        # requiring a second out-of-band write. jq --arg escapes both so a
        # value with quotes or backslashes can't corrupt the JSON.
        RESULT_MODEL="$MODEL"
        [ "$RESULT_MODEL" = "unknown" ] && RESULT_MODEL=""
        # terminal_reason and result: the only place an auth/api death names
        # itself (e.g. is_error=true, terminal_reason="api_error",
        # result="Failed to authenticate: OAuth session expired..." — see
        # 2026-09-28 dispatch-build-20260928-6d1ad2/-d9453d, where stderr was
        # empty and the log only ever showed subtype/num_turns). result is
        # truncated to ~300 chars — it's a diagnostic snippet for a log line
        # and a Discord post, not the archive copy.
        printf '%s' "$line" | jq --arg model "$RESULT_MODEL" --arg effort "${BUILD_EFFORT:-}" '{
            total_cost_usd: .total_cost_usd,
            input_tokens: .usage.input_tokens,
            output_tokens: .usage.output_tokens,
            duration_ms: .duration_ms,
            session_id: .session_id,
            subtype: .subtype,
            num_turns: .num_turns,
            is_error: .is_error,
            terminal_reason: .terminal_reason,
            result: (if (.result | type) == "string" then .result[0:300] else null end),
            model: (if $model == "" then null else $model end),
            effort: (if $effort == "" then null else $effort end)
        }' > "$METADATA_FILE"
        if [ -n "$QUEUE_ID" ]; then
            actual=$(printf '%s' "$line" | jq -r '.total_cost_usd // "?"' 2>/dev/null)
            # Estimate vs actual, every run — the price table above is a guess,
            # and this is the line that makes a bad guess visible instead of
            # letting the ceiling quietly drift out of calibration.
            _log "done: estimated \$$(( EST_MICROS / 1000000 )).$(printf '%02d' $(( (EST_MICROS % 1000000) / 10000 ))) vs actual \$$actual (model=$MODEL)"
        fi
    fi
done

exit 0
