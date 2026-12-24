#!/bin/bash
# Test matrix for bin/watch-build-then-poke.sh.
#
# The script polls a build_queue row every 60s (up to 6h) until it leaves
# pending/in-flight, then pokes Amos. That cadence makes the polling branch
# itself untestable in a heartbeat's time budget, but the immediate-exit
# branch (row is already terminal on the first check) needs no sleep and is
# exactly the path a slow build actually takes when the watcher wakes up
# after the row has long since settled.
#
# Isolation: the script derives its own WS as the parent of its own bin/,
# then hardcodes $WS/data/build_queue.db and $WS/bin/poke-amos.sh from that.
# So this test runs the real script from a throwaway copy of that directory
# shape (fake bin/, fake data/) rather than touching the real DB or actually
# poking Discord.
#
# The polling branches (not-found grace, row appearing late, timeout after
# first seen, unreachable queue) run with WATCH_BUILD_INTERVAL=0 and small
# poll caps, so they need no real sleeps either. The Pi is faked by an `ssh`
# shim on PATH that runs the remote sqlite3 command against a second local DB.
#
# Run: tests/test_watch_build_then_poke.sh   (0 = all pass)

set -uo pipefail

WS="$HOME/.karakos/workspace"
REAL_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bin/watch-build-then-poke.sh"
export WATCH_BUILD_REMOTE=""  # never reach the real Pi queue from a test

TMPROOT="$(mktemp -d)"
mkdir -p "$TMPROOT/bin" "$TMPROOT/data"
cp "$REAL_SCRIPT" "$TMPROOT/bin/watch-build-then-poke.sh"
# the script sources the hosts seam; copy it with the real config so hostnames resolve
REAL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$TMPROOT/bin/lib" "$TMPROOT/lib" "$TMPROOT/config"
cp "$REAL_ROOT/bin/lib/hosts.sh" "$REAL_ROOT/bin/lib/paths.sh" "$TMPROOT/bin/lib/"
cp "$REAL_ROOT/lib/hosts.py" "$REAL_ROOT/lib/paths.py" "$TMPROOT/lib/"
cp "$REAL_ROOT/config/hosts.json" "$REAL_ROOT/config/hosts.example.json" "$TMPROOT/config/"
chmod +x "$TMPROOT/bin/watch-build-then-poke.sh"

POKE_LOG="$TMPROOT/poke.log"
cat > "$TMPROOT/bin/poke-amos.sh" <<'EOF'
#!/bin/bash
echo "$@" >> "$(dirname "${BASH_SOURCE[0]}")/../poke.log"
EOF
chmod +x "$TMPROOT/bin/poke-amos.sh"

DB="$TMPROOT/data/build_queue.db"
SCHEMA="CREATE TABLE build_queue (id TEXT PRIMARY KEY, status TEXT, pr_url TEXT, pr_number INTEGER, repo TEXT);"
sqlite3 "$DB" "$SCHEMA"

# Fake Pi: an ssh shim that rewrites the remote DB path to $REMOTE_TEST_DB and
# runs the remote command locally. FAKE_SSH_FAIL=1 -> exit 255 like a dead
# link. FAKE_SSH_APPEAR_AT=N -> on the Nth call, insert FAKE_SSH_APPEAR_SQL
# first (a row that shows up late, deterministically, with no sleeps).
REMOTE_TEST_DB="$TMPROOT/remote.db"
sqlite3 "$REMOTE_TEST_DB" "$SCHEMA"
SHIMDIR="$TMPROOT/shim"; mkdir -p "$SHIMDIR"
cat > "$SHIMDIR/ssh" <<'EOF2'
#!/bin/bash
[ "${FAKE_SSH_FAIL:-0}" = 1 ] && exit 255
n=$(( $(cat "$FAKE_SSH_COUNTER" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$FAKE_SSH_COUNTER"
if [ -n "${FAKE_SSH_APPEAR_AT:-}" ] && [ "$n" -eq "$FAKE_SSH_APPEAR_AT" ]; then
    sqlite3 "$REMOTE_TEST_DB" "$FAKE_SSH_APPEAR_SQL"
fi
cmd="${!#}"
cmd="${cmd//\~\/.karakos\/workspace\/data\/build_queue.db/$REMOTE_TEST_DB}"
exec bash -c "$cmd"
EOF2
chmod +x "$SHIMDIR/ssh"
export REMOTE_TEST_DB FAKE_SSH_COUNTER="$TMPROOT/ssh.count"
# Run the watcher as if on a non-Pi host with the default (Pi) remote.
remote_run() {
    : > "$FAKE_SSH_COUNTER"
    env -u WATCH_BUILD_REMOTE PATH="$SHIMDIR:$PATH" BUILD_QUEUE_HOST_NODENAME=not-this-host \
        WATCH_BUILD_INTERVAL=0 "$TMPROOT/bin/watch-build-then-poke.sh" "$@"
}

pass=0; fail=0
ok()  { printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }

cleanup() { rm -rf "$TMPROOT"; }
trap cleanup EXIT

echo "watch-build-then-poke.sh test matrix"

# --- already-terminal statuses exit immediately, no 60s sleep --------------
row() { sqlite3 "$DB" "DELETE FROM build_queue; INSERT INTO build_queue (id, status, pr_url) VALUES ('$1', '$2', $3);"; }

row qid-merged merged "'https://github.com/x/y/pull/1'"
: > "$POKE_LOG"
start=$(date +%s)
"$TMPROOT/bin/watch-build-then-poke.sh" qid-merged "note here"
rc=$?; elapsed=$(( $(date +%s) - start ))
[ "$rc" = 0 ] && ok "terminal status (merged): exit 0" || bad "terminal status (merged): exit 0 (got $rc)"
[ "$elapsed" -lt 5 ] && ok "terminal status: returns immediately, no poll sleep" \
                     || bad "terminal status: returns immediately (took ${elapsed}s)"
grep -q "qid-merged" "$POKE_LOG" && grep -q "status=merged" "$POKE_LOG" \
  && grep -q "pull/1" "$POKE_LOG" && grep -q "note here" "$POKE_LOG" \
  && ok "poke message carries id, status, PR url, and the caller's note" \
  || bad "poke message carries id, status, PR url, and the caller's note"

row qid-failed failed NULL
: > "$POKE_LOG"
"$TMPROOT/bin/watch-build-then-poke.sh" qid-failed >/dev/null
grep -q "PR=none" "$POKE_LOG" \
  && ok "missing pr_url reported as PR=none, not a blank/NULL" \
  || bad "missing pr_url reported as PR=none, not a blank/NULL"

row qid-review review NULL
: > "$POKE_LOG"
"$TMPROOT/bin/watch-build-then-poke.sh" qid-review >/dev/null
grep -q "status=review" "$POKE_LOG" \
  && ok "'review' (a non-pending/in-flight status) is treated as terminal" \
  || bad "'review' (a non-pending/in-flight status) is treated as terminal"

# --- not-found is not pending -------------------------------------
sqlite3 "$DB" "DELETE FROM build_queue;"
: > "$POKE_LOG"
WATCH_BUILD_INTERVAL=0 WATCH_BUILD_NOTFOUND_POLLS=3 \
    "$TMPROOT/bin/watch-build-then-poke.sh" qid-ghost "ghost note" >/dev/null
rc=$?
[ "$rc" = 2 ] && ok "row never appears: exit 2 after the not-found grace" \
              || bad "row never appears: exit 2 after the not-found grace (got $rc)"
grep -q "qid-ghost never appeared" "$POKE_LOG" && grep -q "ghost note" "$POKE_LOG" \
  && [ "$(wc -l < "$POKE_LOG")" = 1 ] \
  && ok "row never appears: exactly one distinct 'never appeared' poke" \
  || bad "row never appears: exactly one distinct 'never appeared' poke ($(cat "$POKE_LOG"))"
! grep -q "timing out" "$POKE_LOG" \
  && ok "row never appears: not reported as a 6h pending timeout" \
  || bad "row never appears: not reported as a 6h pending timeout"

# --- timeout budget starts at first sight, not at launch --------------------
row qid-slow pending NULL
: > "$POKE_LOG"
WATCH_BUILD_INTERVAL=0 WATCH_BUILD_MAX_POLLS=4 \
    "$TMPROOT/bin/watch-build-then-poke.sh" qid-slow >/dev/null
rc=$?
[ "$rc" = 1 ] && grep -q "qid-slow still pending" "$POKE_LOG" \
  && ok "row stuck pending: exit 1 with a 'still pending' timeout poke" \
  || bad "row stuck pending: exit 1 with a 'still pending' timeout poke (rc=$rc)"

# --- non-Pi host reads the Pi, and a stale local row cannot shadow it -------
row qid-split pending NULL          # stale desktop copy says pending ...
sqlite3 "$REMOTE_TEST_DB" "DELETE FROM build_queue; INSERT INTO build_queue VALUES ('qid-split','merged','https://github.com/x/y/pull/9',9,'x/y');"
: > "$POKE_LOG"
remote_run qid-split >/dev/null
rc=$?
[ "$rc" = 0 ] && grep -q "status=merged" "$POKE_LOG" && grep -q "pull/9" "$POKE_LOG" \
  && ok "off-Pi: reads the Pi's row (merged), not the stale local 'pending'" \
  || bad "off-Pi: reads the Pi's row, not the stale local one (rc=$rc, $(cat "$POKE_LOG"))"

# --- row appears late on the Pi: grace absorbs it, then normal finish -------
sqlite3 "$REMOTE_TEST_DB" "DELETE FROM build_queue;"
: > "$POKE_LOG"
FAKE_SSH_APPEAR_AT=3 \
FAKE_SSH_APPEAR_SQL="INSERT INTO build_queue VALUES ('qid-late','review',NULL,907,'Org/repo');" \
WATCH_BUILD_NOTFOUND_POLLS=5 remote_run qid-late >/dev/null
rc=$?
[ "$rc" = 0 ] && grep -q "status=review" "$POKE_LOG" \
  && ok "row appears on poll 3 of a 5-poll grace: finishes normally" \
  || bad "row appears on poll 3 of a 5-poll grace: finishes normally (rc=$rc, $(cat "$POKE_LOG"))"
grep -q "https://github.com/Org/repo/pull/907" "$POKE_LOG" \
  && ok "NULL pr_url with pr_number set: PR url built from repo + number" \
  || bad "NULL pr_url with pr_number set: PR url built from repo + number ($(cat "$POKE_LOG"))"

# --- queue unreachable is its own outcome, not 'never appeared' -------------
: > "$POKE_LOG"
FAKE_SSH_FAIL=1 WATCH_BUILD_UNREACHABLE_POLLS=3 remote_run qid-dark >/dev/null
rc=$?
[ "$rc" = 3 ] && grep -q "could not read the pi build queue" "$POKE_LOG" \
  && ! grep -q "never appeared" "$POKE_LOG" \
  && ok "ssh failing: exit 3 with a distinct 'could not read' poke" \
  || bad "ssh failing: exit 3 with a distinct 'could not read' poke (rc=$rc, $(cat "$POKE_LOG"))"

# --- argument validation ----------------------------------------------------
"$TMPROOT/bin/watch-build-then-poke.sh" >/dev/null 2>&1
[ $? -ne 0 ] && ok "no queue-id: non-zero exit" || bad "no queue-id: non-zero exit"

: > "$POKE_LOG"
"$TMPROOT/bin/watch-build-then-poke.sh" "x'; DROP TABLE build_queue; --" >/dev/null 2>&1
rc=$?
[ "$rc" = 64 ] && [ ! -s "$POKE_LOG" ] \
  && ok "queue id with SQL/shell metacharacters: refused (exit 64), no poke" \
  || bad "queue id with SQL/shell metacharacters: refused (exit 64), no poke (got $rc)"

echo
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
