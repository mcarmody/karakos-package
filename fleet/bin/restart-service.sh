#!/usr/bin/env bash
# restart-service.sh — one restart helper for every "restart X, but safely" case.
# ANDURIL consolidation 4.1.1. Generalises relay-restart-when-idle.sh and
# absorbs seven more helpers; the old names remain as shims that exec this
# script (relay-restart-when-idle, supervisor-bounce-when-idle,
# restart-agent-server-when-herald-idle, delayed-restart, restart-after-turn,
# restart-amos-supervisor-verified, restart-interactive-stack, amos-apply-restart).
#
# Usage:
#   restart-service.sh <unit> [options]
#   restart-service.sh <unit>... --after-turn [--delay N]
#   restart-service.sh --stack interactive [--verify-prompt-file F]
#   restart-service.sh [<unit>] --stack supervisor --respawn-session
#
# Wait conditions (distinct semantics, deliberately NOT unified):
#   --when-idle=queue        no build_queue in-flight row and no open dispatch in logs/dispatch-audit.jsonl,
#                            counted once per dispatch id and minus this caller's AMOS_DISPATCH_ID
#                            (set by the dispatch runners; unset when not a dispatch). An unreadable audit log
#                            counts as 0 with a stderr note; a build_queue read failure counts as busy.
#                            If the unit's ActiveEnterTimestamp is strictly newer than when this wait
#                            began, it already restarted and this waiter skips the restart (exit 0).
#                            (was relay-restart-when-idle; gate logic in lib/open_dispatches.py)
#                            [--timeout SECS, default open_dispatches.gate_timeout_s() = STALE_HOURS*3600+300]
#                            [--interval SECS=60]; timeout -> exit 2
#   --when-idle=supervisor   no live amos-batch-* tmux AND leg's pane not mid-turn, retried
#                            30 x 60s; skips paused agents (was supervisor-bounce-when-idle)
#                            [--tmux-session NAME=amos-pty]
#   --when-idle=herald-log   herald-pty-supervisor.log quiet for N seconds
#                            (was restart-agent-server-when-herald-idle)
#                            [--quiet-sec 90] [--max-wait 1800] [--log FILE] [--label L] [--note T]
#                            (env LOG QUIET_SEC MAX_WAIT_SEC LABEL NOTE are honoured)
#   --after-turn             defer via schedule-oneshot.sh so this turn's reply lands first;
#                            default --delay 45 (was restart-after-turn; takes several units)
#   --delay N                (alone) detached sleep N then restart, logged to logs/restarts.log
#                            (was delayed-restart) [--reason TEXT]
# Other:
#   --verify                 after the restart, record old/new pid, state, guard lines to
#                            logs/supervisor-restart.jsonl, ntfy on failure, exit 1 if not ok
#                            (was restart-amos-supervisor-verified; pair with --no-sudo as root)
#   --stack interactive      ordered claude-agent-server, herald-relay, herald-pty-supervisor,
#                            amos-pty-supervisor; logs/restart-interactive-stack.log
#   --stack supervisor       restart the supervisor unit (default amos-pty-supervisor.service)
#                            and, with --respawn-session, force a fresh tmux session via the
#                            sentinel; logs/amos-apply-restart.log (was amos-apply-restart)
#   --user                   systemctl --user, no sudo
#   --no-sudo                plain systemctl (caller already privileged)
#   --dry-run                print the plan, touch nothing, run no probe, exit 0
#
# Dry-run note: the old relay-restart-when-idle --dry-run waited for the queue to
# drain before reporting. Here --dry-run never waits or probes; it prints the plan.
#
# Exit: 0 ok; 1 usage/environment/restart failure; 2 --when-idle=queue timed out.

set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# Never lean on $HOME: detached system-scope units (systemd-run) have none.
WORKSPACE="${AMOS_WORKSPACE:-$(dirname -- "$SCRIPT_DIR")}"
PROG="${RESTART_SERVICE_LEGACY:-restart-service.sh}"

UNITS=()
WHEN_IDLE=""; AFTER_TURN=0; DELAY=""; VERIFY=0; STACK=""; RESPAWN=0
USER_SCOPE=0; NO_SUDO=0; DRY_RUN=0; REASON=""
TIMEOUT=""; INTERVAL=60   # TIMEOUT: empty -> read from lib/open_dispatches.py in the queue branch
TMUX_SESSION=""
QUIET_SEC="${QUIET_SEC:-90}"; MAX_WAIT_SEC="${MAX_WAIT_SEC:-1800}"
HLOG="${LOG:-${AMOS_WORKSPACE:-$KARAKOS_HOME}/logs/herald-pty-supervisor.log}"
# SIRANNON rest-of-fleet flip: once herald is hosted by karakos-host (data/shards.json transport=stream) its PTY log goes
# quiet for good, so the "herald idle" gate would open at once. Watch the host's log instead AND require that no herald row
# is claimed (a long turn writes few host log lines). An explicit LOG=... still wins.
HERALD_HOSTED=0
if [ -z "${LOG:-}" ] && python3 "$WORKSPACE/lib/shard_transport.py" herald -q 2>/dev/null; then
  HERALD_HOSTED=1; HLOG="${AMOS_WORKSPACE:-$KARAKOS_HOME}/logs/karakos-host/herald.log"
fi
herald_row_idle() { [ "$HERALD_HOSTED" = 0 ] || python3 "$WORKSPACE/bin/sirannon_pilot_check.py" --peek --target herald >/dev/null 2>&1; }
LABEL="${LABEL:-restart-service}"
NOTE="${NOTE:-}"
VERIFY_PROMPT_FILE=""

die() { echo "$*" >&2; exit 1; }
usage() { sed -n '2,50p' "${BASH_SOURCE[0]}"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --when-idle=*)  WHEN_IDLE="${1#*=}"; shift ;;
    --when-idle)    WHEN_IDLE="${2:?--when-idle needs a value}"; shift 2 ;;
    --after-turn)   AFTER_TURN=1; shift ;;
    --delay)        DELAY="${2:?--delay needs a value}"; shift 2 ;;
    --verify)       VERIFY=1; shift ;;
    --stack)        STACK="${2:?--stack needs a value}"; shift 2 ;;
    --respawn-session) RESPAWN=1; shift ;;
    --user)         USER_SCOPE=1; shift ;;
    --no-sudo)      NO_SUDO=1; shift ;;
    --dry-run)      DRY_RUN=1; shift ;;
    --reason)       REASON="${2:?--reason needs a value}"; shift 2 ;;
    --timeout)      TIMEOUT="${2:?--timeout needs a value}"; shift 2 ;;
    --interval)     INTERVAL="${2:?--interval needs a value}"; shift 2 ;;
    --tmux-session) TMUX_SESSION="${2:?--tmux-session needs a value}"; shift 2 ;;
    --quiet-sec)    QUIET_SEC="${2:?--quiet-sec needs a value}"; shift 2 ;;
    --max-wait)     MAX_WAIT_SEC="${2:?--max-wait needs a value}"; shift 2 ;;
    --log)          HLOG="${2:?--log needs a value}"; shift 2 ;;
    --label)        LABEL="${2:?--label needs a value}"; shift 2 ;;
    --note)         NOTE="${2:?--note needs a value}"; shift 2 ;;
    --verify-prompt-file) VERIFY_PROMPT_FILE="${2:?--verify-prompt-file needs a value}"; shift 2 ;;
    -h|--help)      usage; exit 0 ;;
    --)             shift; while [ $# -gt 0 ]; do UNITS+=("$1"); shift; done ;;
    -*)             die "unknown argument: $1" ;;
    *)              UNITS+=("$1"); shift ;;
  esac
done

# ---- validation -----------------------------------------------------------
case "$WHEN_IDLE" in ""|queue|supervisor|herald-log) ;; *) die "unknown --when-idle mode: $WHEN_IDLE (queue|supervisor|herald-log)" ;; esac
case "$STACK" in ""|interactive|supervisor) ;; *) die "unknown --stack: $STACK (interactive|supervisor)" ;; esac
if [ "$RESPAWN" = 1 ] && [ "$STACK" != supervisor ]; then die "--respawn-session needs --stack supervisor"; fi
if [ -n "$STACK" ] && { [ -n "$WHEN_IDLE" ] || [ "$AFTER_TURN" = 1 ] || [ -n "$DELAY" ]; }; then
  die "--stack cannot combine with --when-idle/--after-turn/--delay"
fi
if [ ${#UNITS[@]} -gt 1 ] && [ "$AFTER_TURN" != 1 ]; then
  die "more than one unit given (${UNITS[*]}); only --after-turn takes several"
fi
if [ "$STACK" = interactive ] && [ ${#UNITS[@]} -gt 0 ]; then
  die "--stack interactive takes no unit (it restarts a fixed ordered set)"
fi
if [ -n "$WHEN_IDLE" ] && { [ "$AFTER_TURN" = 1 ] || [ -n "$DELAY" ]; }; then
  die "--when-idle cannot combine with --after-turn/--delay"
fi

# ---- stream-hosted shards (SIRANNON stage 4, docs/sirannon-primary-flip.md) -----------------------------
# A `<shard>-pty-supervisor` unit whose shard data/shards.json says "transport": "stream" is stopped on purpose:
# karakos-host hosts it. `systemctl restart` STARTS a stopped unit, which would put a second primary on the queue
# (amos_supervisor.py also refuses, exit 43: this is the first of two guards). Read from the registry through
# lib/shard_transport.py, never hard-coded. The host's own restart is bin/host-restart-when-idle.sh.
stream_hosted() {  # $1 unit name -> 0 when it is the PTY supervisor of a stream-hosted shard
  local u="${1%.service}" shard
  case "$u" in *-pty-supervisor) shard="${u%-pty-supervisor}" ;; *) return 1 ;; esac
  python3 "$WORKSPACE/lib/shard_transport.py" "$shard" -q 2>/dev/null
}
skip_stream_note() {
  echo "$PROG: skipping $1: its shard is hosted by karakos-host (transport=stream); restart karakos-host-${1%-pty-supervisor*}.service with bin/host-restart-when-idle.sh instead" >&2
}
if [ -z "$STACK" ]; then
  _kept=()
  for _u in "${UNITS[@]}"; do
    if stream_hosted "$_u"; then skip_stream_note "${_u%.service}"; else _kept+=("$_u"); fi
  done
  if [ ${#UNITS[@]} -gt 0 ] && [ ${#_kept[@]} -eq 0 ]; then exit 0; fi
  UNITS=("${_kept[@]}")
elif [ "$STACK" = supervisor ] && stream_hosted "${UNITS[0]:-amos-pty-supervisor.service}"; then
  skip_stream_note "${UNITS[0]:-amos-pty-supervisor}"
  exit 0
fi

# ---- privilege prefix (per-mode legacy fidelity) --------------------------
# Old scripts differed: relay/supervisor/stack/apply used `sudo -n`; herald-log,
# delayed-restart and restart-after-turn used plain `sudo`; verified ran bare.
if [ "$USER_SCOPE" = 1 ]; then
  SYSCTL=(systemctl --user)
elif [ "$NO_SUDO" = 1 ]; then
  SYSCTL=(systemctl)
elif [ "$WHEN_IDLE" = herald-log ] || [ "$AFTER_TURN" = 1 ] || { [ -n "$DELAY" ] && [ -z "$WHEN_IDLE" ]; }; then
  SYSCTL=(sudo systemctl)
else
  SYSCTL=(sudo -n systemctl)
fi
PLAIN_CTL=(systemctl); [ "$USER_SCOPE" = 1 ] && PLAIN_CTL=(systemctl --user)

ts_local() { date '+%Y-%m-%d %H:%M:%S %Z'; }
plan() { echo "  $*"; }
begin_plan() { echo "restart-service plan (dry-run) [$PROG]:"; }
end_plan() { echo "dry-run: nothing executed"; exit 0; }

# ---- shared: restart + optional verification ------------------------------
JSONL="${AMOS_WORKSPACE:-$KARAKOS_HOME}/logs/supervisor-restart.jsonl"
NTFY="https://ntfy.sh/karakos-9044b90a062f"

verify_after() {  # $1 unit, $2 old pid, $3 rc
  local unit="$1" old="$2" rc="$3" state new nrest guard verdict=ok title
  # Flock drops when the old process's fd closes; give the new one room to settle.
  sleep 20
  state=$("${PLAIN_CTL[@]}" is-active "$unit" 2>/dev/null)
  new=$("${PLAIN_CTL[@]}" show -p MainPID --value "$unit" 2>/dev/null)
  nrest=$("${PLAIN_CTL[@]}" show -p NRestarts --value "$unit" 2>/dev/null)
  guard=$(journalctl -u "$unit" --since "-2 min" --no-pager 2>/dev/null \
          | grep -icE "another supervisor|already running|refus|flock" || true)
  [ "$rc" -ne 0 ] && verdict=restart-command-failed
  [ "$state" != "active" ] && verdict=not-active
  { [ -z "$new" ] || [ "$new" = "0" ]; } && verdict=no-main-pid
  [ "$new" = "$old" ] && [ -n "$old" ] && [ "$old" != "0" ] && verdict=pid-did-not-change
  mkdir -p "$(dirname "$JSONL")"
  printf '{"ts":"%s","unit":"%s","old_pid":"%s","new_pid":"%s","state":"%s","nrestarts":"%s","guard_lines":%s,"rc":%s,"verdict":"%s"}\n' \
    "$(date -Is)" "$unit" "$old" "$new" "$state" "$nrest" "${guard:-0}" "$rc" "$verdict" >> "$JSONL"
  # Restarting needs root, so the log may be created root-owned in a user tree.
  [ "$(id -u)" = "0" ] && chown --reference="$WORKSPACE" "$JSONL" 2>/dev/null
  if [ "$verdict" != "ok" ]; then
    title="$unit restart FAILED ($verdict)"
    [ "$unit" = amos-pty-supervisor.service ] && title="amos supervisor restart FAILED ($verdict)"
    curl -s --max-time 15 -X POST "$NTFY" \
      -H "Title: $title" -H "Priority: high" \
      --data-binary "state=$state rc=$rc old=$old new=$new — see $JSONL" >/dev/null 2>&1
    return 1
  fi
  return 0
}

plan_verify() {
  plan "verify: sleep 20, then record old/new MainPID, state, NRestarts, guard lines -> $JSONL; ntfy on failure; exit 1 if not ok"
}

# =========================================================================
# --stack interactive  (was restart-interactive-stack.sh)
# =========================================================================
run_stack_interactive() {
  local slog="${AMOS_WORKSPACE:-$KARAKOS_HOME}/logs/restart-interactive-stack.log"
  local stack=(claude-agent-server.service herald-relay.service herald-pty-supervisor.service amos-pty-supervisor.service)
  local _s _ks=()
  for _s in "${stack[@]}"; do   # a stream-hosted shard's PTY unit is not restarted (it would START it)
    if stream_hosted "$_s"; then skip_stream_note "${_s%.service}"; else _ks+=("$_s"); fi
  done
  stack=("${_ks[@]}")
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: stack=interactive (ordered, continues past a failed unit)"
    plan "units: ${stack[*]}"
    local u; for u in "${stack[@]}"; do plan "restart-cmd: ${SYSCTL[*]} restart $u (then sleep 3, is-active)"; done
    plan "log: $slog"
    [ -n "$VERIFY_PROMPT_FILE" ] && plan "after amos restart: sleep 45, poke-amos.sh --source self <contents of $VERIFY_PROMPT_FILE>"
    end_plan
  fi
  mkdir -p "$(dirname "$slog")"
  slogf() { echo "[$(TZ=America/Los_Angeles date '+%Y-%m-%d %H:%M:%S %Z')] $1" >> "$slog"; }
  slogf "=== interactive stack restart begin ==="
  local svc state
  for svc in "${stack[@]}"; do
    slogf "restarting $svc"
    if "${SYSCTL[@]}" restart "$svc"; then
      sleep 3
      state=$(systemctl is-active "$svc" 2>/dev/null)
      slogf "  $svc -> $state"
    else
      slogf "  ERROR: restart $svc failed"
    fi
  done
  if [ -n "$VERIFY_PROMPT_FILE" ] && [ -f "$VERIFY_PROMPT_FILE" ]; then
    slogf "waiting 45s for amos supervisor readiness, then poking verification"
    sleep 45
    if "$WORKSPACE/bin/poke-amos.sh" --source self "$(cat "$VERIFY_PROMPT_FILE")"; then
      slogf "verification poke sent"
    else
      slogf "ERROR: verification poke failed"
    fi
  fi
  slogf "=== interactive stack restart end ==="
  exit 0
}

# =========================================================================
# --stack supervisor [--respawn-session]  (was amos-apply-restart.sh)
# =========================================================================
run_stack_supervisor() {
  local unit="${UNITS[0]:-amos-pty-supervisor.service}"
  local tsess="${TMUX_SESSION:-amos-pty}"
  local alog="${AMOS_WORKSPACE:-$KARAKOS_HOME}/logs/amos-apply-restart.log"
  local why="${REASON:-applying SYSTEM_PROMPT.md rename + respawn hook}"
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: stack=supervisor respawn-session=$RESPAWN"
    plan "units: $unit"
    plan "restart-cmd: ${SYSCTL[*]} restart $unit (FATAL + leave session alone if it fails)"
    plan "wait: up to 40 x 0.5s for ActiveState=active and MainPID changed"
    if [ "$RESPAWN" = 1 ]; then
      plan "check: grep pop_respawn_request in projects/pty-supervisor/amos_supervisor.py (FATAL if absent)"
      plan "respawn: sleep 5, then sudo -u ${HOUSEHOLD_USER:-$(stat -c '%U' "$WORKSPACE" 2>/dev/null || id -un)} bash skills/restart-and-recover/scripts/request-respawn.sh \"$why\""
      plan "wait: up to 60s for tmux session $tsess session_created to change"
      plan "verify: sentinel consumed, claude cmdline has --system-prompt-file and no --resume"
    fi
    plan "log (stdout+stderr appended): $alog"
    end_plan
  fi
  mkdir -p "$(dirname "$alog")"
  exec >>"$alog" 2>&1
  echo "===== $(date -Is) apply-restart starting ====="
  local old_pid old_tmux new_tmux new_pid state cmd
  old_pid="$(systemctl show "$unit" -p MainPID --value)"
  old_tmux="$(tmux display-message -p -t "$tsess" '#{session_created}' 2>/dev/null || echo unknown)"
  echo "before: supervisor pid=${old_pid} tmux_created=${old_tmux}"
  echo "--- restarting ${unit}"
  if ! "${SYSCTL[@]}" restart "$unit"; then
    echo "FATAL: systemctl restart failed; leaving the session alone"
    exit 1
  fi
  for _ in $(seq 1 40); do
    state="$(systemctl show "$unit" -p ActiveState --value)"
    new_pid="$(systemctl show "$unit" -p MainPID --value)"
    if [[ "$state" == "active" && -n "$new_pid" && "$new_pid" != "0" && "$new_pid" != "$old_pid" ]]; then
      echo "supervisor up: pid=${new_pid}"
      break
    fi
    sleep 0.5
  done
  if [ "$RESPAWN" != 1 ]; then
    echo "===== $(date -Is) apply-restart done ====="
    exit 0
  fi
  if ! grep -q "pop_respawn_request" "${WORKSPACE}/projects/pty-supervisor/amos_supervisor.py"; then
    echo "FATAL: running code has no pop_respawn_request; sentinel would never be consumed"
    exit 1
  fi
  sleep 5
  echo "--- requesting fresh respawn via sentinel"
  sudo -u "${HOUSEHOLD_USER:-$(stat -c '%U' "$WORKSPACE" 2>/dev/null || id -un)}" bash "${WORKSPACE}/skills/restart-and-recover/scripts/request-respawn.sh" \
    "$why" || echo "WARN: request script returned non-zero"
  for _ in $(seq 1 60); do
    new_tmux="$(tmux display-message -p -t "$tsess" '#{session_created}' 2>/dev/null || echo unknown)"
    if [[ "$new_tmux" != "$old_tmux" && "$new_tmux" != "unknown" ]]; then
      echo "tmux respawned: created=${new_tmux} (was ${old_tmux})"
      break
    fi
    sleep 1
  done
  sleep 3
  echo "--- verification"
  echo "sentinel consumed: $([[ -f "${AMOS_WORKSPACE:-$KARAKOS_HOME}/state/amos-respawn-request" ]] && echo 'NO - still present' || echo yes)"
  cmd="$(pgrep -a -f 'claude .*--system-prompt-file' | head -1)"
  if [[ -n "$cmd" ]]; then
    echo "claude cmdline: ${cmd}"
    case "$cmd" in
      *SYSTEM_PROMPT.generated.md*) echo "RESULT: OK - running on SYSTEM_PROMPT.generated.md" ;;
      *SYSTEM_PROMPT.md*) echo "RESULT: OK - running on SYSTEM_PROMPT.md" ;;
      *) echo "RESULT: WRONG PROMPT PATH" ;;
    esac
    case "$cmd" in
      *--resume*) echo "RESULT: WARNING - session was resumed, not fresh" ;;
      *) echo "RESULT: OK - no --resume flag" ;;
    esac
  else
    echo "RESULT: FAIL - no claude process with --system-prompt-file found."
    echo "  This is the silent-fallback case: spawn() skips the flag when the"
    echo "  path is missing, leaving a stock agent. Check the path in"
    echo "  amos_supervisor.py against what is on disk."
    pgrep -a -f 'claude ' | head -3
  fi
  echo "===== $(date -Is) apply-restart done ====="
  exit 0
}

if [ "$STACK" = interactive ]; then run_stack_interactive; fi
if [ "$STACK" = supervisor ]; then run_stack_supervisor; fi

# ---- everything below needs at least one unit ------------------------------
if [ ${#UNITS[@]} -eq 0 ]; then
  if [ "$AFTER_TURN" = 1 ]; then
    echo "Usage: restart-after-turn.sh SERVICE [SERVICE...] [--delay SECONDS]" >&2
  else
    echo "Usage: $PROG <unit> [--when-idle=queue|supervisor|herald-log] [--after-turn] [--delay N] [--verify] [--stack ...] [--user] [--dry-run]" >&2
  fi
  exit 1
fi

# =========================================================================
# --after-turn  (was restart-after-turn.sh)
# =========================================================================
if [ "$AFTER_TURN" = 1 ]; then
  d="${DELAY:-45}"
  cmdstr="${SYSCTL[*]} restart ${UNITS[*]}"
  alabel="deferred-restart-$(echo "${UNITS[*]}" | tr ' .' '--' | cut -c1-40)"
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: after-turn delay=${d}s"
    plan "units: ${UNITS[*]}"
    plan "schedule: $SCRIPT_DIR/schedule-oneshot.sh \"$alabel\" \"+${d}sec\" \"$cmdstr\""
    end_plan
  fi
  "$SCRIPT_DIR/schedule-oneshot.sh" "$alabel" "+${d}sec" "$cmdstr" || exit $?
  echo "Restart of ${UNITS[*]} scheduled in ${d}s — this turn's reply will land first."
  exit 0
fi

# =========================================================================
# --delay alone  (was delayed-restart.sh)
# =========================================================================
if [ -n "$DELAY" ] && [ -z "$WHEN_IDLE" ]; then
  svc="${UNITS[0]}"
  reason="${REASON:-no reason given}"
  rlog="$SCRIPT_DIR/../logs/restarts.log"
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: delay=${DELAY}s (detached)"
    plan "units: $svc"
    plan "log: $rlog <- \"<iso-ts> | restart | $svc | delay=${DELAY}s | $reason\""
    plan "restart-cmd: nohup bash -c 'sleep $DELAY && ${SYSCTL[*]} restart $svc' (backgrounded, disowned)"
    end_plan
  fi
  echo "$(date -Iseconds) | restart | $svc | delay=${DELAY}s | $reason" >> "$rlog" || exit 1
  # DELAY/unit passed positionally to the inner shell, never interpolated.
  nohup bash -c 'sleep "$1" && shift && "$@"' _ "$DELAY" "${SYSCTL[@]}" restart "$svc" >/dev/null 2>&1 &
  pid=$!
  disown
  echo "Scheduled restart of $svc in ${DELAY}s (pid $pid)"
  exit 0
fi

UNIT="${UNITS[0]}"

# =========================================================================
# --when-idle=queue  (was relay-restart-when-idle.sh)
# =========================================================================
if [ "$WHEN_IDLE" = queue ]; then
  PYTHON="${RESTART_SERVICE_PYTHON:-$WORKSPACE/.venv/bin/python}"
  # One definition of the give-up time: lib/open_dispatches.py (STALE_HOURS*3600 + 300). --timeout overrides.
  if [ -z "$TIMEOUT" ]; then
    TIMEOUT="$(python3 "$SCRIPT_DIR/../lib/open_dispatches.py" --timeout 2>/dev/null)"
    [[ "$TIMEOUT" =~ ^[0-9]+$ ]] || die "cannot read the gate timeout from lib/open_dispatches.py"
  fi
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: when-idle=queue"
    plan "units: $UNIT"
    plan "gate: build_queue in-flight rows + open dispatches in logs/dispatch-audit.jsonl, one count per dispatch id, minus AMOS_DISPATCH_ID (unreadable audit log counts as 0 with a stderr note; build_queue read failure counts as busy); poll every ${INTERVAL}s, give up after ${TIMEOUT}s with exit 2"
    plan "restart-cmd: ${SYSCTL[*]} restart $UNIT"
    [ "$VERIFY" = 1 ] && plan_verify
    end_plan
  fi
  [ -x "$PYTHON" ] || die "no python at $PYTHON"
  log() { echo "[$(ts_local)] $*"; }
  inflight_count() {  # prints the gate count; exits non-zero (no output) if build_queue cannot be read
    "$PYTHON" - <<'PY'
import os, sys
sys.path.insert(0, (os.environ.get("AMOS_WORKSPACE") or os.environ["KARAKOS_CORE"]) + "/lib")
import build_queue
import open_dispatches
rows = build_queue.list_items(status="in-flight", limit=100000)
print(len(open_dispatches.gate_keys(rows, self_id=os.environ.get("AMOS_DISPATCH_ID") or None)))
PY
  }
  export AMOS_WORKSPACE="$WORKSPACE"
  waiter_start=$(date +%s)
  deadline=$(( $(date +%s) + TIMEOUT ))
  while :; do
    n="$(inflight_count)" || n="build-queue-unreadable"
    if [ "$n" = "0" ]; then
      last_start_raw=$("${PLAIN_CTL[@]}" show -p ActiveEnterTimestamp --value "$UNIT" 2>/dev/null || true)
      if [ -n "$last_start_raw" ] && last_start=$(date -d "$last_start_raw" +%s 2>/dev/null) \
          && [[ "$last_start" =~ ^[0-9]+$ ]] && [ "$last_start" -gt "$waiter_start" ]; then
        log "$UNIT already restarted since this wait began — skipping"
        exit 0
      fi
      log "build queue idle — restarting $UNIT"
      old=""; [ "$VERIFY" = 1 ] && old=$("${PLAIN_CTL[@]}" show -p MainPID --value "$UNIT" 2>/dev/null)
      if "${SYSCTL[@]}" restart "$UNIT"; then rc=0; else rc=$?; fi
      if [ "$VERIFY" = 1 ]; then
        verify_after "$UNIT" "$old" "$rc" || exit 1
        log "restarted $UNIT (verified)"; exit 0
      fi
      if [ "$rc" -ne 0 ]; then
        log "restart failed (needs privilege?)" >&2
        exit 1
      fi
      log "restarted $UNIT"
      exit 0
    fi
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then
      log "timed out after ${TIMEOUT}s with in_flight=$n — NOT restarting" >&2
      exit 2
    fi
    log "in_flight=$n — waiting ${INTERVAL}s"
    "$WORKSPACE/bin/wait-for.sh" --sleep "$INTERVAL" >/dev/null 2>&1 || sleep "$INTERVAL"
  done
fi

# =========================================================================
# --when-idle=supervisor  (was supervisor-bounce-when-idle.sh)
# =========================================================================
if [ "$WHEN_IDLE" = supervisor ]; then
  SERVICE="$UNIT"
  TSESS="${TMUX_SESSION:-amos-pty}"
  AGENT="${SERVICE%-pty-supervisor}"
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: when-idle=supervisor"
    plan "units: $SERVICE"
    plan "pause-check: python3 $WORKSPACE/bin/lib/agent_pause.py --is-paused $AGENT (paused -> exit 0, no bounce)"
    plan "gate: busy while a LIVE amos-batch-* tmux exists (claude running and mid-turn or active <5min; dead ones reaped; see bin/batch-tmux-busy.sh) or tmux pane '$TSESS' shows 'esc to interrupt'; retry 30 x 60s, then exit 1 (no restart)"
    plan "restart-cmd: ${SYSCTL[*]} restart $SERVICE (single attempt), sleep 15, is-active check"
    [ "$VERIFY" = 1 ] && plan_verify
    end_plan
  fi
  # Agent pause: a paused leg's unit is meant to stay down. Fails open.
  if python3 "$WORKSPACE/bin/lib/agent_pause.py" --is-paused "$AGENT" 2>/dev/null; then
    echo "$SERVICE is paused (agent-pause) — not bouncing"
    exit 0
  fi
  busy() {
    # Reaps dead amos-batch-* sessions, ignores idle ones; busy only if one is live.
    "$WORKSPACE/bin/batch-tmux-busy.sh" >/dev/null 2>&1 && return 0
    tmux capture-pane -t "$TSESS" -p 2>/dev/null | grep -q "esc to interrupt" && return 0
    return 1
  }
  for _ in $(seq 1 30); do
    if ! busy; then
      old=""; [ "$VERIFY" = 1 ] && old=$("${PLAIN_CTL[@]}" show -p MainPID --value "$SERVICE" 2>/dev/null)
      "${SYSCTL[@]}" restart "$SERVICE"; rc=$?
      if [ "$VERIFY" = 1 ]; then
        verify_after "$SERVICE" "$old" "$rc" && { echo "$SERVICE bounced and active"; exit 0; }
        echo "$SERVICE did not come back active after bounce" >&2
        exit 1
      fi
      [ "$rc" -ne 0 ] && exit "$rc"   # old script ran under set -e
      sleep 15
      if "${SYSCTL[@]}" is-active --quiet "$SERVICE"; then
        echo "$SERVICE bounced and active"
        exit 0
      fi
      echo "$SERVICE did not come back active after bounce" >&2
      exit 1
    fi
    sleep 60
  done
  echo "no idle window in 30min; $SERVICE not bounced" >&2
  exit 1
fi

# =========================================================================
# --when-idle=herald-log  (was restart-agent-server-when-herald-idle.sh)
# =========================================================================
if [ "$WHEN_IDLE" = herald-log ]; then
  SERVICE="$UNIT"
  POKE="$WORKSPACE/bin/poke-amos.sh"
  if [ "$DRY_RUN" = 1 ]; then
    begin_plan
    plan "mode: when-idle=herald-log"
    plan "units: $SERVICE"
    plan "gate: $HLOG mtime quiet >= ${QUIET_SEC}s$([ "$HERALD_HOSTED" = 1 ] && echo ' and no claimed herald row (hosted by karakos-host)') (missing log -> restart anyway; poll 10s; after ${MAX_WAIT_SEC}s restart anyway)"
    plan "restart-cmd: ${SYSCTL[*]} restart $SERVICE"
    [ -n "$NOTE" ] && plan "after: $POKE --source self \"Restarted $SERVICE after herald went idle. $NOTE\""
    [ "$VERIFY" = 1 ] && plan_verify
    end_plan
  fi
  hlog() { echo "[$(date -Iseconds)] $LABEL: $*"; }
  start_ts=$(date +%s)
  hlog "watching $HLOG; quiet=${QUIET_SEC}s max=${MAX_WAIT_SEC}s"
  while :; do
    if [[ ! -f "$HLOG" ]]; then
      hlog "log missing; restarting anyway"
      break
    fi
    last_mtime=$(stat -c %Y "$HLOG")
    now=$(date +%s)
    quiet=$(( now - last_mtime ))
    elapsed=$(( now - start_ts ))
    if (( quiet >= QUIET_SEC )) && herald_row_idle; then
      hlog "herald idle for ${quiet}s; restarting $SERVICE"
      break
    fi
    if (( elapsed >= MAX_WAIT_SEC )); then
      hlog "max wait ${MAX_WAIT_SEC}s exceeded; restarting $SERVICE anyway"
      break
    fi
    sleep 10
  done
  old=""; [ "$VERIFY" = 1 ] && old=$("${PLAIN_CTL[@]}" show -p MainPID --value "$SERVICE" 2>/dev/null)
  "${SYSCTL[@]}" restart "$SERVICE"; rc=$?
  if [ "$VERIFY" = 1 ]; then
    verify_after "$SERVICE" "$old" "$rc" || exit 1
  elif [ "$rc" -ne 0 ]; then
    exit "$rc"   # old script ran under set -e
  fi
  hlog "$SERVICE restarted"
  # Poke Amos only when the caller passes NOTE (routine gitops restarts must not).
  if [[ -n "$NOTE" && -x "$POKE" ]]; then
    "$POKE" --source self "Restarted $SERVICE after herald went idle. $NOTE"
  fi
  exit 0
fi

# =========================================================================
# immediate restart, optionally --verify  (was restart-amos-supervisor-verified.sh)
# =========================================================================
if [ "$DRY_RUN" = 1 ]; then
  begin_plan
  plan "mode: immediate"
  plan "units: $UNIT"
  plan "restart-cmd: ${SYSCTL[*]} restart $UNIT"
  [ "$VERIFY" = 1 ] && plan_verify
  end_plan
fi
old=""; [ "$VERIFY" = 1 ] && old=$("${PLAIN_CTL[@]}" show -p MainPID --value "$UNIT" 2>/dev/null)
"${SYSCTL[@]}" restart "$UNIT"; rc=$?
if [ "$VERIFY" = 1 ]; then
  verify_after "$UNIT" "$old" "$rc" || exit 1
  exit 0
fi
exit "$rc"
