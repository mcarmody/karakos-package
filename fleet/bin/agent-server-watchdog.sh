#!/bin/bash
# agent-server-watchdog.sh — restart claude-agent-server.service when it
# stops answering its own /health endpoint, even though the process is
# still alive.
#
# Why: a startup step that blocks forever (such as a model download from an
# unreachable CDN) can hang the server before it opens its listening socket.
# systemd's Restart=always never fires: Type=simple only watches whether the
# PID exits, and this PID never does. Meanwhile every channel answers "Agent
# server unavailable" with no fallback.
#
# The durable fix is Type=notify + WatchdogSec (see bin/apply-supervisor-
# watchdog.sh and projects/pty-supervisor/sd_notify.py for the pattern
# already used on every pty-supervisor leg). That requires instrumenting
# claude-agent-server.py itself to emit WATCHDOG=1 pings tied to real
# liveness, a real code change to a large, load-bearing file. This script is
# the cheap external check instead, in the same shape as crab-leg-watchdog.sh
# (cron interval, HTTP probe, heartbeat touch). Restarting is safe here because
# claude-agent-server is a stateless message router over sqlite.
#
# Fires the restart AND tells Herald every time it fires, so an outage is never
# silent.
#
# Retired 2026-09-23 (#255) as a "dead script with no caller" — true, because
# its cron line had never been installed. Reinstated 2026-09-26 (KARAKOS
# AUDIT H2): the agent-server did NOT move off the Pi at TARTARUS (it is the
# broker every desktop leg dials), it is still Type=simple with no
# WatchdogSec, and the only other checks are `systemctl is-active` (in
# check-cron-heartbeats.py), which a wedged-but-alive process passes.
# (The old kerberos.sh probed the same URL; it was removed unscheduled.)
# On the Pi: config/crontab.pi.known-good, heartbeat
# agent-server-watchdog. Exit 0 = healthy or restarted cleanly; 1 = the
# restart itself failed, so the heartbeat goes stale and cron-health says so.
#
# The same probe also guards the desktop broker pair. The defaults are for the
# agent-server; a desktop cron sets WATCHDOG_UNIT, WATCHDOG_HEALTH_URL and
# WATCHDOG_LABEL to watch the broker and agent-server there, with their own
# heartbeats (config/crontab.known-good). Where those units are system units,
# the cron keeps WATCHDOG_USER_UNIT=0.
# WATCHDOG_USER_UNIT=1 (systemctl --user with the bus env) stays for a host
# that runs the pair as user units.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WS="${KARAKOS_WORKSPACE:-$KARAKOS_HOME}"
UNIT="${WATCHDOG_UNIT:-claude-agent-server.service}"
HEALTH_URL="${WATCHDOG_HEALTH_URL:-http://127.0.0.1:18791/health}"
USER_UNIT="${WATCHDOG_USER_UNIT:-0}"
LABEL="${WATCHDOG_LABEL:-agent-server-watchdog}"
TIMEOUT_SEC=15
PROBES=3          # restart only if ALL probes fail
PROBE_GAP_SEC=5

# Deliberately NOT `curl -f`: /health's own "ok" field reflects whether every
# CONFIGURED agent is currently alive (disabled agents, inactive pty-
# supervisor legs, etc. all read false there in normal steady state), and it
# answers HTTP 503 whenever ok=false. Tested live 2026-09-05: a perfectly
# healthy agent-server 503'd because telchar/daimon are disabled and several
# legs were inactive — `curl -f` would have restarted a fine process on a
# fixed interval forever. The ONLY thing this watchdog cares about is
# whether the process answers HTTP at all, within a timeout — that's what a
# wedged startup (tonight's actual failure) fails at, not the ok field.
# Any HTTP status counts as alive, 404 and 5xx included: this watchdog catches a
# process that no longer answers at all, not one that answers with an error.
# The Pi agent-server's /health is 503 in normal steady state; the desktop
# broker's /v1/health is 200 (both checked 2026-10-29).
responds() {
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time "${1:-$TIMEOUT_SEC}" "$HEALTH_URL" 2>/dev/null)"
    [ -n "$code" ] && [ "$code" != "000" ]
}

# systemctl for $UNIT. USER_UNIT=1: a user unit, so `systemctl --user`
# with the bus env set explicitly (CLAUDE.md "Service Management": without it
# the bus error hides the real fault). USER_UNIT=0: a system unit, so
# restart goes through sudo and show is a plain read (Pi and desktop today).
unit_ctl() {
    if [ "$USER_UNIT" = "1" ]; then
        XDG_RUNTIME_DIR="/run/user/$(id -u)" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
            systemctl --user "$@"
    elif [ "$1" = "restart" ]; then
        sudo -n systemctl "$@"
    else
        systemctl "$@"
    fi
}

# --selftest: the negative control bin/verify-gates.sh requires. Proves the
# probe reports a dead endpoint as dead (the case this watchdog exists for)
# and a live one as live. Exits before any restart logic below.
if [ "${1:-}" = "--selftest" ]; then
    fail=0
    port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
    HEALTH_URL="http://127.0.0.1:$port/health"; TIMEOUT_SEC=2
    if responds; then echo "SELFTEST FAIL: a closed port read as healthy"; fail=1; else echo "ok: closed port reads as wedged"; fi
    python3 -m http.server "$port" --bind 127.0.0.1 >/dev/null 2>&1 &
    srv=$!
    for _ in 1 2 3 4 5 6 7 8 9 10; do responds && break; sleep 0.3; done
    if responds; then echo "ok: live endpoint reads as healthy"; else echo "SELFTEST FAIL: a live endpoint read as wedged"; fail=1; fi
    kill "$srv" 2>/dev/null; wait "$srv" 2>/dev/null
    [ "$fail" -eq 0 ] && echo "SELFTEST PASS"
    exit "$fail"
fi

# Three probes (15 s each, 5 s apart): a single slow answer under load is not
# a wedge. Restart only when every probe fails (2026-10-03: two 8 s probes
# restarted a working server while /status was flooding systemctl).
probe_all_failed() {
    for i in $(seq 1 "$PROBES"); do
        responds && return 1
        [ "$i" -lt "$PROBES" ] && sleep "$PROBE_GAP_SEC"
    done
    return 0
}

# A unit systemd started moments ago (the 05:57 daily restart, a deploy, a
# restart by hand) may not have opened its socket yet. Give it a grace window
# rather than restarting a process mid-startup; a genuine startup wedge is
# still caught on the next cycle once the window has passed.
# Known limit: ActiveEnterTimestampMonotonic is CLOCK_MONOTONIC (stops in
# suspend) while /proc/uptime includes suspend, so after a host sleep a fresh
# unit looks older than it is and the grace may not apply; the backoff stamp
# below then limits the damage to one early restart.
STARTUP_GRACE_SEC=90
started="$(unit_ctl show -p ActiveEnterTimestampMonotonic --value "$UNIT" 2>/dev/null)"
now_us="$(awk '{printf "%d", $1 * 1000000}' /proc/uptime)"
if [ -n "$started" ] && [ "$started" -gt 0 ] 2>/dev/null \
   && [ $(( (now_us - started) / 1000000 )) -lt "$STARTUP_GRACE_SEC" ]; then
    exit 0
fi

if ! probe_all_failed; then
    [ -e "$HOME/.karakos/state/watchdog-last-restart-$UNIT" ] && rm -f "$HOME/.karakos/state/watchdog-last-restart-$UNIT"
    exit 0
fi

# An operator's stop is not a wedge (review of PR #1541, 2026-10-29). Two
# things count as deliberate: a hold file (~/.karakos/state/watchdog-hold-
# <unit>, with or without the .service suffix), or a unit that is disabled or
# masked AND ActiveState=inactive. Everything else is restarted: a running
# deaf unit whatever its enablement, a failed one, a plain `systemctl stop` of
# an enabled unit (use the hold file for maintenance). A deliberate stop logs
# and exits 3, so the cron's `&& touch` skips the heartbeat and a hold longer
# than max_age_minutes reads stale on purpose (3 is distinct from flock -n's
# 1 on contention).
enabled="$(unit_ctl is-enabled "$UNIT" 2>/dev/null)"
active="$(unit_ctl show -p ActiveState --value "$UNIT" 2>/dev/null)"
state_dir="$HOME/.karakos/state"
stopped_on_purpose=""
if [ -e "$state_dir/watchdog-hold-$UNIT" ] || [ -e "$state_dir/watchdog-hold-${UNIT%.service}" ]; then
    stopped_on_purpose="hold file $state_dir/watchdog-hold-${UNIT%.service}[.service]"
else
    case "$enabled:$active" in
        disabled:inactive|masked:inactive|masked-runtime:inactive) stopped_on_purpose="is-enabled=$enabled ActiveState=$active" ;;
    esac
fi
if [ -n "$stopped_on_purpose" ]; then
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ): $UNIT not answering but $stopped_on_purpose (stopped on purpose) — not restarting"
    exit 3
fi

# Backoff: one restart per unit per RESTART_BACKOFF_SEC while the unit stays
# deaf. The stamp is removed on any healthy cycle (above), so it only counts
# consecutive failures. Inside the window: log, no restart, no poke, exit 1 so
# the heartbeat goes stale. A negative age (clock jump after a WSL2 resume)
# is treated as expired.
RESTART_BACKOFF_SEC=600
mkdir -p "$state_dir"
stamp="$state_dir/watchdog-last-restart-$UNIT"
if [ -e "$stamp" ]; then
    mtime=$(stat -c %Y "$stamp" 2>/dev/null) || mtime=0
    since=$(( $(date +%s) - mtime ))
    if [ "$since" -ge 0 ] && [ "$since" -lt "$RESTART_BACKOFF_SEC" ]; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ): $UNIT still not answering ${since}s after the last restart — backing off (no restart, no poke)"
        exit 1
    fi
fi
touch "$stamp"

ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "$ts: $UNIT not answering $HEALTH_URL after $PROBES probes — restarting"

unit_ctl restart "$UNIT" 2>&1
rc=$?

if [ "$rc" -eq 0 ]; then
    msg="$LABEL: $UNIT was wedged (health check failed $PROBES times) — restarted at $ts"
else
    msg="$LABEL: $UNIT was wedged AND the restart itself failed (rc=$rc) — needs a human at $ts"
fi

echo "$msg"
alert="$(mktemp)"
printf '%s\n' "$msg" > "$alert"
# poke-amos.sh itself posts through the just-restarted agent-server's own
# queue broker, so a poke made in the same breath as the restart can race
# it and fail with HTTP 000 (confirmed live 2026-09-05) even though the
# restart succeeded and the poke works fine a moment later. Not fatal:
# this loop runs every 2 minutes, so a missed alert on a clean restart is
# heard next cycle if anything is still wrong, and the log line above
# stands regardless.
# The poke rides a queue path that may be the unit just restarted (the
# WATCHDOG_POKE_HEALTH_URL target). After a clean restart, wait for that path
# (up to POKE_WAIT_SEC) and try the poke twice.
# A failed restart (rc != 0) pokes once, at once: nothing is coming back up.
# Regular poke, not a buzz (buzzes are for Amos shards only).
POKE_HEALTH_URL="${WATCHDOG_POKE_HEALTH_URL:-$HEALTH_URL}"
POKE_WAIT_SEC=20
poke_path_up() {
    [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$POKE_HEALTH_URL" 2>/dev/null)" != "000" ]
}
if [ "$rc" -eq 0 ]; then
    # First give the restarted unit its own startup window (RECOVER_WAIT_SEC,
    # bounded so the run stays inside the 2-minute cron slot: ~55 s of probes
    # + 45 s here + pokes). A restart that does not bring the unit back (port
    # conflict, bad config) exits 1 below, so a crash-loop shows as a stale
    # heartbeat, not green. Then wait for the poke path separately.
    RECOVER_WAIT_SEC=45
    t0=$(date +%s)
    until responds 3 || [ $(( $(date +%s) - t0 )) -ge "$RECOVER_WAIT_SEC" ]; do sleep 5; done
    t0=$(date +%s)
    until poke_path_up || [ $(( $(date +%s) - t0 )) -ge "$POKE_WAIT_SEC" ]; do sleep 5; done
    # Still deaf but active or activating: a slow start, not a dead unit. Keep
    # the clean-restart message; the next cycle's probes and the backoff
    # (exit 1, no heartbeat) own the failure signal if it never comes up.
    if ! responds && ! unit_ctl show -p ActiveState --value "$UNIT" 2>/dev/null | grep -qx 'active\|activating'; then
        rc=2
        msg="$LABEL: $UNIT was wedged, restarted at $ts, and is STILL not answering $HEALTH_URL — needs a human"
        echo "$msg"
        printf '%s\n' "$msg" > "$alert"
    fi
fi
if ! bash "$WS/bin/poke-amos.sh" --agent herald --source "$LABEL" --file "$alert" 2>&1; then
    poked=1
    if [ "$rc" -eq 0 ]; then
        sleep 5
        bash "$WS/bin/poke-amos.sh" --agent herald --source "$LABEL" --file "$alert" 2>&1 && poked=0
    fi
    [ "$poked" -eq 0 ] || echo "$LABEL: poke to herald also failed (restart race or the poke path is down) — logged, not fatal"
fi
rm -f "$alert"
[ "$rc" -eq 0 ]
