#!/usr/bin/env bash
# timeout.sh -- run a command with a wall-clock timeout, compatible with bash 3.2.
#
# Can be sourced for `run_with_timeout SECONDS CMD...` or executed directly:
#   bash bin/lib/timeout.sh SECONDS CMD...
#
# Uses GNU `timeout` when present on PATH. Otherwise falls back to a small
# Python helper that keeps stdin, starts CMD in its own process group, forwards
# TERM and INT, stops the whole group (TERM, then KILL after 5s) on timeout,
# returns 124 on timeout, and passes through CMD's exit code otherwise.

_TIMEOUT_PY='
import os, signal, subprocess, sys, time

def _kill_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except OSError:
        pass

def _group_alive(pid):
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True

def main():
    secs = float(sys.argv[1])
    cmd = sys.argv[2:]
    p = subprocess.Popen(cmd, start_new_session=True)
    got_sig = [None]

    def _forward(signum, _frame):
        got_sig[0] = signum
        _kill_group(p.pid, signum)

    signal.signal(signal.SIGTERM, _forward)
    signal.signal(signal.SIGINT, _forward)

    try:
        rc = p.wait(timeout=secs)
    except subprocess.TimeoutExpired:
        _kill_group(p.pid, signal.SIGTERM)
        # The command itself may be gone while a child that ignores TERM runs on.
        end = time.monotonic() + 5
        while _group_alive(p.pid) and time.monotonic() < end:
            p.poll()
            time.sleep(0.05)
        _kill_group(p.pid, signal.SIGKILL)
        p.wait()
        return 124
    if got_sig[0] is not None and rc < 0:
        return 128 + (-rc)
    if rc < 0:
        return 128 + (-rc)
    return rc

sys.exit(main())
'

run_with_timeout() {
    local secs="$1"
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "$secs" "$@"
    else
        python3 -c "$_TIMEOUT_PY" "$secs" "$@"
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    if [[ $# -lt 2 ]]; then
        echo "usage: $0 SECONDS CMD..." >&2
        exit 2
    fi
    _secs="$1"
    shift
    if command -v timeout >/dev/null 2>&1; then
        exec timeout "$_secs" "$@"
    else
        exec python3 -c "$_TIMEOUT_PY" "$_secs" "$@"
    fi
fi
