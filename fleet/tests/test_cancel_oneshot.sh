#!/bin/bash
# Test matrix for bin/cancel-oneshot.sh — shipped 2026-07-24 after two real
# oneshots were "cancelled" (systemctl on the wrong scope, silently) and one
# of them re-fired finished work; tightened again 2026-07-29 after a pasted
# "oneshot-foo.timer" label produced "oneshot-oneshot-foo" and reported the
# same cheerful no-op success. Zero test coverage since.
#
# Uses a throwaway ONESHOT_SPOOL_DIR (the script honors the env override) and
# a test label distinctive enough (zz-cot-test-*) that it can never collide
# with a real oneshot, so this is safe to run against the real user systemd
# manager — every case here either targets a unit that was never armed, or
# one this script itself arms and tears down.
#
# Run: tests/test_cancel_oneshot.sh   (0 = all pass)

set -uo pipefail

WS="$HOME/.karakos/workspace"
SCRIPT="$WS/bin/cancel-oneshot.sh"

pass=0; fail=0
ok()  { printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }

# cancel-oneshot.sh sets these itself before its own check; this test's own
# pre-flight check needs them too, since a caller's shell (e.g. this test run
# via the Bash tool) does not always inherit them from the login session.
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"

if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo "skip: no user systemd manager reachable in this environment"
  exit 0
fi

TMPROOT="$(mktemp -d /tmp/cancel-oneshot-test-XXXXXX)"
export ONESHOT_SPOOL_DIR="$TMPROOT/spool"
mkdir -p "$ONESHOT_SPOOL_DIR"

cleanup() {
  systemctl --user stop "oneshot-zz-cot-test-armed.timer" >/dev/null 2>&1
  systemctl --user stop "oneshot-zz-cot-test-armed.service" >/dev/null 2>&1
  systemctl --user reset-failed "oneshot-zz-cot-test-armed.timer" "oneshot-zz-cot-test-armed.service" >/dev/null 2>&1
  rm -rf "$TMPROOT"
}
trap cleanup EXIT

echo "cancel-oneshot.sh test matrix"

# --- usage --------------------------------------------------------------------
"$SCRIPT" >/tmp/cot-out.$$ 2>&1; rc=$?
[ "$rc" -eq 1 ] && ok "no args: exit 1" || bad "no args: exit 1 (got $rc)"

# --- --list with an empty spool ------------------------------------------------
"$SCRIPT" --list >/tmp/cot-out.$$ 2>&1; rc=$?
[ "$rc" -eq 0 ] && ok "--list: exit 0" || bad "--list: exit 0 (got $rc)"
grep -q "(none)" /tmp/cot-out.$$ && ok "--list on an empty spool reports (none)" \
  || bad "expected (none) with an empty spool dir"

# --- cancelling a label that was never armed -----------------------------------
"$SCRIPT" "zz-cot-test-never-armed" >/tmp/cot-out.$$ 2>&1; rc=$?
[ "$rc" -eq 0 ] && ok "cancel on a never-armed label: exit 0" \
  || bad "cancel on a never-armed label: exit 0 (got $rc)"
grep -q "not armed: zz-cot-test-never-armed (nothing to cancel)" /tmp/cot-out.$$ \
  && ok "reports 'not armed' honestly rather than a false 'cancelled'" \
  || bad "expected an explicit 'not armed' message"

# --- spool-only cancel: no systemd unit, just a leftover spool file -----------
SPOOL_FILE="$ONESHOT_SPOOL_DIR/oneshot-zz-cot-test-spool-only.oneshot"
cat > "$SPOOL_FILE" <<'EOF'
LABEL: zz-cot-test-spool-only
WHEN: 2026-01-01 00:00:00
FIRE_AT: 1
CREATED_AT: 2026-01-01T00:00:00-07:00
UNIT: oneshot-zz-cot-test-spool-only
COMMAND:
true
EOF

"$SCRIPT" "zz-cot-test-spool-only" >/tmp/cot-out.$$ 2>&1; rc=$?
[ "$rc" -eq 0 ] && ok "cancel with only a spool entry: exit 0" \
  || bad "cancel with only a spool entry: exit 0 (got $rc)"
[ ! -f "$SPOOL_FILE" ] && ok "spool entry removed" || bad "spool entry must be removed"
grep -q "removed spool entry" /tmp/cot-out.$$ && ok "reports the spool removal" \
  || bad "expected a 'removed spool entry' line"
grep -q "^cancelled: zz-cot-test-spool-only" /tmp/cot-out.$$ \
  && ok "reports 'cancelled', not 'not armed', when the spool entry did exist" \
  || bad "a real removal must report 'cancelled', not the not-armed fallback"

# --- label normalization: .timer / .service / .oneshot / oneshot- prefix all
#     resolve to the same unit label as the bare form --------------------------
BASE="zz-cot-test-normalize"
for VARIANT in "$BASE" "oneshot-$BASE" "$BASE.timer" "$BASE.service" "$BASE.oneshot" "oneshot-$BASE.timer"; do
  f="$ONESHOT_SPOOL_DIR/oneshot-$BASE.oneshot"
  printf 'LABEL: %s\nCOMMAND:\ntrue\n' "$BASE" > "$f"
  "$SCRIPT" "$VARIANT" >/tmp/cot-out.$$ 2>&1
  if [ -f "$f" ]; then
    bad "variant '$VARIANT' did not resolve to the same spool file as '$BASE'"
  else
    ok "variant '$VARIANT' resolves to the same unit label"
  fi
done

# --- a real armed timer + service is actually stopped, not just spooled-away --
systemd-run --user --unit="oneshot-zz-cot-test-armed" --on-active=6000 \
  --timer-property=AccuracySec=1us /bin/true >/dev/null 2>&1
sleep 0.3
if systemctl --user list-timers --all 2>/dev/null | grep -q "oneshot-zz-cot-test-armed"; then
  cat > "$ONESHOT_SPOOL_DIR/oneshot-zz-cot-test-armed.oneshot" <<'EOF'
LABEL: zz-cot-test-armed
COMMAND:
true
EOF
  "$SCRIPT" "zz-cot-test-armed" >/tmp/cot-out.$$ 2>&1; rc=$?
  [ "$rc" -eq 0 ] && ok "cancel of a real armed timer: exit 0" \
    || bad "cancel of a real armed timer: exit 0 (got $rc)"
  grep -q "stopped oneshot-zz-cot-test-armed.timer" /tmp/cot-out.$$ \
    && ok "reports stopping the timer unit" || bad "expected 'stopped ...timer'"
  if systemctl --user list-timers --all 2>/dev/null | grep -q "oneshot-zz-cot-test-armed"; then
    bad "timer is still listed as armed after cancel"
  else
    ok "timer is no longer listed as armed after cancel"
  fi
else
  echo "  skip  real-armed-timer case (systemd-run --user could not arm a test timer here)"
fi

rm -f /tmp/cot-out.$$

echo
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]
