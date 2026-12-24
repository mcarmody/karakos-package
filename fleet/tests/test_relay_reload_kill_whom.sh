#!/bin/bash
# Regression test for bin/relay-reload.sh (2026-09-04 review,
# item #3): `systemctl kill -s HUP` defaults to --kill-whom=all, which also
# signals the relay's CHILDREN (poke-amos.sh, the claude gate subprocess),
# both of which terminate on SIGHUP by default. A reload issued mid-poke()
# drops a message addressed to Amos permanently — advance_cursor() already
# ran and the cron backstop only covers the whole process being dead.
#
# This test never touches a real unit or sends a real signal to anything —
# per this build's constraints. It stubs `systemctl` with a fake recorder
# script placed first on PATH, points relay-reload.sh at a fake user unit
# file so it takes the --user branch, and asserts the exact argv the real
# systemctl would have received.
#
# Run: tests/test_relay_reload_kill_whom.sh   (0 = all pass)

set -uo pipefail

WS="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$WS/bin/relay-reload.sh"

pass=0; fail=0
ok()  { printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }

TMPDIR_T=$(mktemp -d)
trap 'rm -rf "$TMPDIR_T"' EXIT

FAKE_HOME="$TMPDIR_T/home"
mkdir -p "$FAKE_HOME/.config/systemd/user"
touch "$FAKE_HOME/.config/systemd/user/fake-relay.service"

RECORD="$TMPDIR_T/systemctl-calls.log"
BINDIR="$TMPDIR_T/bin"
mkdir -p "$BINDIR"
cat > "$BINDIR/systemctl" <<EOF
#!/bin/bash
echo "\$*" >> "$RECORD"
# Answer is-active as active so relay-reload.sh proceeds to the kill call;
# no-op (echo only) for everything else, including the kill itself — no
# real signal is ever sent anywhere.
if [[ "\$*" == *"is-active"* ]]; then exit 0; fi
exit 0
EOF
chmod +x "$BINDIR/systemctl"

HOME="$FAKE_HOME" PATH="$BINDIR:$PATH" bash "$SCRIPT" fake-relay >/dev/null 2>&1
rc=$?

[ "$rc" -eq 0 ] || { bad "relay-reload.sh exited $rc (expected 0)"; }

if grep -q -- '--user kill --kill-whom=main -s HUP fake-relay.service' "$RECORD" 2>/dev/null; then
  ok "systemctl kill called with --kill-whom=main (not the default 'all')"
else
  bad "expected '--user kill --kill-whom=main -s HUP fake-relay.service' in recorded calls, got:
$(cat "$RECORD" 2>/dev/null || echo '  (no calls recorded)')"
fi

if grep -qE -- '(^| )kill -s HUP fake-relay\.service' "$RECORD" 2>/dev/null; then
  bad "found a kill call WITHOUT --kill-whom=main — would default to --kill-whom=all"
else
  ok "no whole-cgroup ('all') kill call recorded"
fi

echo
if [ "$fail" -gt 0 ]; then
  echo "FAIL — $fail/$((pass+fail)) failed"
  exit 1
fi
echo "PASS — $pass/$pass passed"
