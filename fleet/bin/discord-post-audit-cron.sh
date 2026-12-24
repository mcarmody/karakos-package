#!/usr/bin/env bash
# Watch for the double-post bug instead of waiting to notice it.
#
# discord-post-audit.py cross-references every [discord-wire] POST against the
# [discord-out] send-site records.  Exit 1 means either an unidentified sender
# or the same message body on the wire twice.  Both are the bug.
#
# Only the window since the last clean run is audited, so a single incident
# pokes once instead of every two hours until the log rotates.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WS=$KARAKOS_HOME
STATE=$WS/state/discord-post-audit-since
LOG=$WS/logs/discord-post-audit.log
BLIND=$WS/state/discord-post-audit-blind-count
BLIND_LIMIT=3   # consecutive no-wire-record runs (~6h at the 2h cadence) before one alert

mkdir -p "$(dirname "$STATE")"
SINCE=$(cat "$STATE" 2>/dev/null)
[ -n "$SINCE" ] || SINCE=$(date -d '2 hours ago' +%Y-%m-%dT%H:%M:%S)
NOW=$(date +%Y-%m-%dT%H:%M:%S)

OUT=$("$WS/bin/discord-post-audit.py" --since "$SINCE" 2>&1)
RC=$?

{
  echo "=== $(date -Is) since=$SINCE rc=$RC"
  echo "$OUT"
} >> "$LOG"

# rc=1 with no wire records at all means instrumentation is down, not a dupe.
#
# Name the ACTUAL finding in the poke. This used to say "double-post or
# unidentified send site" for every non-zero exit, so on 2026-08-06 a stale-regex
# guard tripping sent the investigation hunting a double-post that did not exist
# — the audit has four distinct failure modes and three of them are not that.
if [ "$RC" -ne 0 ] && ! grep -q 'no \[discord-wire\] records' <<<"$OUT"; then
  FINDING=$(grep -m1 -E 'ORPHAN WIRE|DUPLICATE BODY|WITNESS DUPLICATE|DROPPED POST|UNKNOWN OUTCOME|LATE FLUSH|PUMP_RE is stale' <<<"$OUT" \
            || echo "unclassified failure")
  # Prose never goes in argv: the payload is a template file, interpolated into
  # a tmp file and handed over with --file so no byte of the finding line or the
  # explanatory text is ever parsed by the shell (grants-alert, 2026-09-05).
  MSG=$(mktemp /tmp/discord-post-audit-alert.XXXXXX)
  python3 - "$WS/bin/prompts/discord-post-audit-alert.md" "$MSG" "$RC" "$SINCE" "$FINDING" <<'PY'
import sys
tpl, out, rc, since, finding = sys.argv[1:6]
text = open(tpl).read().replace("{{RC}}", rc).replace("{{SINCE}}", since).replace("{{FINDING}}", finding)
open(out, "w").write(text)
PY
  "$WS/bin/poke-amos.sh" --file "$MSG"
  rm -f "$MSG"
fi

# Blind-state watch. "No wire records" stays quiet for a single run (a genuinely
# idle window), but a run of them means the audit is reading a log that carries
# no instrumentation — the 2026-10-08 finding, where the Pi copy ran blind for a
# week behind a silent rc=1. Alert once when the streak reaches BLIND_LIMIT, with
# the same --file template mechanism as the findings above; reset on any run
# that saw wire records.
if [ "$RC" -ne 0 ] && grep -q 'no \[discord-wire\] records' <<<"$OUT"; then
  N=$(( $(cat "$BLIND" 2>/dev/null || echo 0) + 1 ))
  echo "$N" > "$BLIND"
  if [ "$N" -eq "$BLIND_LIMIT" ]; then
    MSG=$(mktemp /tmp/discord-post-audit-blind.XXXXXX)
    python3 - "$WS/bin/prompts/discord-post-audit-blind.md" "$MSG" "$N" "$(hostname)" <<'PY'
import sys
tpl, out, n, host = sys.argv[1:5]
text = open(tpl).read().replace("{{RUNS}}", n).replace("{{HOST}}", host)
open(out, "w").write(text)
PY
    "$WS/bin/poke-amos.sh" --file "$MSG"
    rm -f "$MSG"
  fi
else
  echo 0 > "$BLIND"
fi

# Advance the window regardless: a repeat incident produces a fresh record, and
# holding the window open would re-poke on the same one forever.
echo "$NOW" > "$STATE"
exit 0
