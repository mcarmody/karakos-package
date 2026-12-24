#!/bin/bash
# Test matrix for bin/commitment.sh.
#
# Shipped without coverage; fixed 2026-08-22 after a real bug: cmd_add and
# cmd_cancel built python source by interpolating shell variables (action
# text, cancel reasons) directly into a `python3 -c "..."` string. A value
# containing a single quote broke the embedded python literal (confirmed:
# `commitment.sh add "it's a test"` threw SyntaxError and wrote nothing); a
# crafted value that closes the quote and appends valid python is a command
# injection vector, and these strings can originate from agent-generated
# commitment text, not just hand-typed input. Fixed by passing values via
# sys.argv instead of embedding them in source. This test locks that in.
#
# Runs against a throwaway copy of the script pointed at a temp commitments
# file (commitment.sh has no env override for COMMITMENTS_FILE, so the test
# sed-patches a copy rather than touching the real workspace log).
#
# Run: tests/test_commitment.sh   (0 = all pass)

set -uo pipefail

WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$WS/bin/commitment.sh"

pass=0; fail=0
ok()  { printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }

TMPDIR=$(mktemp -d)
trap 'rm -rf "$TMPDIR"' EXIT

# The script resolves COMMITMENTS_FILE from KARAKOS_HOME (bin/lib/paths.sh), so
# run a copy beside a copy of the seam with KARAKOS_HOME pointed at the temp dir.
mkdir -p "$TMPDIR/bin/lib"
SCRIPT="$TMPDIR/bin/commitment.sh"
CFILE="$TMPDIR/commitments.jsonl"
cp "$SRC" "$SCRIPT"
cp "$WS/bin/lib/paths.sh" "$TMPDIR/bin/lib/paths.sh"
export KARAKOS_HOME="$TMPDIR"
chmod +x "$SCRIPT"

valid_jsonl() {
    python3 -c "
import json, sys
with open('$CFILE') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        json.loads(line)
" 2>/dev/null
}

# --- usage / bad args ---

out=$("$SCRIPT" 2>&1); rc=$?
[ "$rc" -ne 0 ] && echo "$out" | grep -q "Usage:" && ok "no args: usage + nonzero exit" || bad "no args: usage + nonzero exit (rc=$rc)"

out=$("$SCRIPT" complete 2>&1); rc=$?
[ "$rc" -ne 0 ] && echo "$out" | grep -q "Usage: commitment.sh complete" || bad "complete with no id: usage"
[ "$rc" -ne 0 ] && ok "complete with no id: nonzero exit"

out=$("$SCRIPT" add 2>&1); rc=$?
[ "$rc" -ne 0 ] && ok "add with no action: nonzero exit" || bad "add with no action: nonzero exit"

# --- list on empty/missing file ---

out=$("$SCRIPT" list 2>&1)
echo "$out" | grep -q "No commitments." && ok "list: empty file reports no commitments" || bad "list: empty file reports no commitments (got: $out)"

# --- add: plain ---

out=$("$SCRIPT" add "plain action" 2h 2>&1)
id1=$(echo "$out" | grep -oP 'Added: \K[a-z0-9_]+')
[ -n "$id1" ] && ok "add: returns an id" || bad "add: returns an id (got: $out)"
valid_jsonl && ok "add: file remains valid JSONL" || bad "add: file remains valid JSONL"

# --- the regression case: quotes, backslash, embedded double-quote ---

out=$("$SCRIPT" add "it's a \"test\" with \\backslash" 2h 2>&1); rc=$?
[ "$rc" -eq 0 ] || bad "add: apostrophe+quote+backslash action does not error (rc=$rc, out=$out)"
[ "$rc" -eq 0 ] && ok "add: apostrophe+quote+backslash action does not error"
valid_jsonl && ok "add: file still valid JSONL after special-char action" || bad "add: file still valid JSONL after special-char action"
python3 -c "
import json
with open('$CFILE') as f:
    lines = [json.loads(l) for l in f if l.strip()]
match = [l for l in lines if l.get('event') == 'commit' and 'backslash' in l.get('action', '')]
assert len(match) == 1, match
assert match[0]['action'] == '''it's a \"test\" with \\\\backslash''', match[0]['action']
" 2>$TMPDIR/err && ok "add: special-char action round-trips exactly" || bad "add: special-char action round-trips exactly ($(cat $TMPDIR/err))"

# --- add: injection payload must NOT execute, only be stored as inert text ---

payload="x'); import os; os.system('touch $TMPDIR/PWNED'); y=('"
out=$("$SCRIPT" add "$payload" 2h 2>&1); rc=$?
[ "$rc" -eq 0 ] || bad "add: injection-shaped action does not error (rc=$rc)"
[ ! -e "$TMPDIR/PWNED" ] && ok "add: injection-shaped action does not execute" || bad "add: injection-shaped action EXECUTED — command injection"
valid_jsonl && ok "add: file still valid JSONL after injection-shaped action" || bad "add: file still valid JSONL after injection-shaped action"

# --- add: deadline resolution shapes ---

for d in 2h tomorrow eod garbage; do
    out=$("$SCRIPT" add "deadline test $d" "$d" 2>&1)
    echo "$out" | grep -qP 'deadline: \d{4}-\d{2}-\d{2}T' && ok "add: deadline '$d' resolves to an ISO timestamp" || bad "add: deadline '$d' resolves to an ISO timestamp (got: $out)"
done

# --- list: shows open commitments with due-in / overdue framing ---

out=$("$SCRIPT" list 2>&1)
echo "$out" | grep -q "open commitment(s):" && ok "list: reports open commitment count" || bad "list: reports open commitment count"
echo "$out" | grep -qP "due in|OVERDUE" && ok "list: shows due-in/overdue framing" || bad "list: shows due-in/overdue framing"

# --- complete: removes from open set, idempotent-safe on unknown id ---

out=$("$SCRIPT" complete "$id1" 2>&1)
echo "$out" | grep -q "Completed: $id1" && ok "complete: reports completion" || bad "complete: reports completion"
out=$("$SCRIPT" list 2>&1)
echo "$out" | grep -q "$id1" && bad "complete: id no longer appears in list" || ok "complete: id no longer appears in list"

out=$("$SCRIPT" complete "nonexistent_id_zzz" 2>&1); rc=$?
echo "$out" | grep -q "Warning: no open commitment" && ok "complete: unknown id warns" || bad "complete: unknown id warns"
[ "$rc" -eq 0 ] && ok "complete: unknown id still exits 0 (idempotent)" || bad "complete: unknown id still exits 0"

# --- cancel: quote-bearing reason round-trips, removes from open set ---

out=$("$SCRIPT" add "to be cancelled" 2h 2>&1)
id2=$(echo "$out" | grep -oP 'Added: \K[a-z0-9_]+')
out=$("$SCRIPT" cancel "$id2" "duplicate of another's task" 2>&1)
echo "$out" | grep -q "Cancelled: $id2" && ok "cancel: reports cancellation" || bad "cancel: reports cancellation"
valid_jsonl && ok "cancel: file valid JSONL after quote-bearing reason" || bad "cancel: file valid JSONL after quote-bearing reason"
python3 -c "
import json
with open('$CFILE') as f:
    lines = [json.loads(l) for l in f if l.strip()]
match = [l for l in lines if l.get('event') == 'cancel' and l.get('id') == '$id2']
assert len(match) == 1, match
assert match[0]['reason'] == \"duplicate of another's task\", match[0]['reason']
" 2>$TMPDIR/err2 && ok "cancel: reason round-trips exactly" || bad "cancel: reason round-trips exactly ($(cat $TMPDIR/err2))"

out=$("$SCRIPT" list 2>&1)
echo "$out" | grep -q "$id2" && bad "cancel: id no longer appears in list" || ok "cancel: id no longer appears in list"

# --- cancel: default reason when omitted ---

out=$("$SCRIPT" add "cancel no reason" 2h 2>&1)
id3=$(echo "$out" | grep -oP 'Added: \K[a-z0-9_]+')
out=$("$SCRIPT" cancel "$id3" 2>&1)
echo "$out" | grep -q "no reason given" && ok "cancel: defaults reason when omitted" || bad "cancel: defaults reason when omitted (got: $out)"

# --- compact: preserves only open commitments, rotates a backup ---

"$SCRIPT" add "stays open" 2h >/dev/null 2>&1
before_open=$("$SCRIPT" list 2>&1 | grep -c '^\s*\[')
out=$("$SCRIPT" compact 2>&1); rc=$?
[ "$rc" -eq 0 ] && ok "compact: exits 0" || bad "compact: exits 0"
[ -f "$CFILE.1" ] && ok "compact: writes a backup file" || bad "compact: writes a backup file"
valid_jsonl && ok "compact: resulting file is valid JSONL" || bad "compact: resulting file is valid JSONL"
after_open=$("$SCRIPT" list 2>&1 | grep -c '^\s*\[')
[ "$before_open" -eq "$after_open" ] && ok "compact: preserves the same open-commitment count ($before_open)" || bad "compact: preserves open-commitment count (before=$before_open after=$after_open)"

echo
echo "commitment.sh: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
