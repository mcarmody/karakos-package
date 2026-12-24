#!/usr/bin/env bash
# ui-preview.sh — serve a UI over http and hand back a URL Playwright can use.
#
#   ui-preview.sh serve <path>              # static dir or .html file, or a repo
#   ui-preview.sh serve <path> --port 8931
#   ui-preview.sh stop <port>
#   ui-preview.sh stop --all
#   ui-preview.sh list
#   ui-preview.sh selftest
#
# WHY THIS EXISTS (2026-08-05, friction-proposals): 42 hand-rolled server
# launches across 6 sessions and 5 days, each rediscovering the same traps in
# the same order — Playwright refuses file:// (4 sessions, 4 dead tool calls);
# `sleep 2` instead of a readiness gate (one ERR_CONNECTION_REFUSED, with the
# correct wait-for.sh guard derived ten seconds later and then lost); teardown
# by bare `pkill -f`, which the safety rail blocks (2 rail hits); and a port
# held for fifty minutes by an orphan.
#
# Ports come from a fixed table rather than being picked out of the air, so two
# sessions previewing the same thing on consecutive nights do not land on 8931
# and 8899 by coincidence and cannot collide.

set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../bin/lib/paths.sh"

WORKSPACE="${AMOS_WORKSPACE:-$KARAKOS_HOME}"
STATE_DIR="${AMOS_WORKSPACE:-$KARAKOS_HOME}/data/ui-preview"
DEFAULT_TIMEOUT=60

# Fixed per-purpose ports. Deterministic beats ad hoc: a session that reconnects
# to a preview it started an hour ago finds it where it left it.
port_for() {
  case "$1" in
    static)  echo 8801 ;;
    repo)    echo 5199 ;;
    *)       echo 8801 ;;
  esac
}

die() { echo "ui-preview: $*" >&2; exit 1; }

url_encode_path() {
  python3 - "$1" <<'PY'
import sys, urllib.parse
print(urllib.parse.quote(sys.argv[1]))
PY
}

record() {  # port kind dir pid
  mkdir -p "$STATE_DIR"
  printf '{"port":%s,"kind":"%s","dir":"%s","pid":%s,"started":"%s"}\n' \
    "$1" "$2" "$3" "$4" "$(date -Iseconds)" > "$STATE_DIR/$1.json"
}

cmd_serve() {
  local target="${1:-}"; shift || true
  [ -n "$target" ] || die "serve needs a path"
  [ -e "$target" ] || die "no such path: $target"

  local port="" kind dir file=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --port) port="$2"; shift 2 ;;
      *) die "unknown flag: $1" ;;
    esac
  done

  if [ -f "$target" ]; then
    dir="$(cd "$(dirname "$target")" && pwd)"
    file="$(basename "$target")"
    kind=static
  elif [ -f "$target/package.json" ]; then
    dir="$(cd "$target" && pwd)"
    kind=repo
  else
    dir="$(cd "$target" && pwd)"
    kind=static
  fi
  [ -n "$port" ] || port="$(port_for "$kind")"

  # Already up on that port? Reuse it rather than starting a second one.
  if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$port/"; then
    # stderr: stdout is the URL and nothing else, so $(...) capture stays clean.
    echo "ui-preview: reusing the server already on $port" >&2
  else
    # `setsid --fork`, with all three fds closed. Backgrounding alone is not
    # enough, and plain `setsid` is not either: it execs in place when already a
    # process-group leader, keeping the caller's stdout, so
    # `url=$(ui-preview serve ...)` hangs forever on a pipe the server still
    # holds. Verified both ways. Every hand-rolled launch in the friction log ran
    # bare and never captured its output, which is why nobody hit this.
    mkdir -p "$STATE_DIR"
    if [ "$kind" = repo ]; then
      ( cd "$dir" && setsid --fork npx vite --port "$port" --host 127.0.0.1 \
          </dev/null >"$STATE_DIR/$port.log" 2>&1 & )
    else
      ( cd "$dir" && setsid --fork python3 -m http.server "$port" --bind 127.0.0.1 \
          </dev/null >"$STATE_DIR/$port.log" 2>&1 & )
    fi

    # Gate on readiness. Never `sleep` — the whole point of the 02:46
    # ERR_CONNECTION_REFUSED is that a fixed delay is a guess.
    if ! "$WORKSPACE/bin/wait-for.sh" \
          "curl -s -o /dev/null http://127.0.0.1:$port/" \
          --timeout "$DEFAULT_TIMEOUT" --interval 2 >/dev/null 2>&1; then
      echo "ui-preview: server on $port never became ready in ${DEFAULT_TIMEOUT}s" >&2
      [ -s "$STATE_DIR/$port.log" ] && tail -20 "$STATE_DIR/$port.log" >&2
      exit 1
    fi
  fi

  local pid
  pid="$(ss -lptn "sport = :$port" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)"
  record "$port" "$kind" "$dir" "${pid:-0}"

  local url="http://127.0.0.1:$port/"
  [ -n "$file" ] && url="$url$(url_encode_path "$file")"
  echo "$url"
  echo "ui-preview: stop it with  $0 stop $port" >&2
}

cmd_stop() {
  local port="${1:-}"
  [ -n "$port" ] || die "stop needs a port, or --all"
  if [ "$port" = "--all" ]; then
    local any_failed=0
    for f in "$STATE_DIR"/*.json; do
      [ -e "$f" ] || continue
      cmd_stop "$(basename "$f" .json)" || any_failed=1
    done
    return "$any_failed"
  fi

  local state_file="$STATE_DIR/$port.json"
  local pid="" ss_pid=""
  if [ -f "$state_file" ]; then
    pid="$(grep -o '"pid":[0-9]*' "$state_file" 2>/dev/null | cut -d: -f2)"
  fi
  ss_pid="$(ss -lptn "sport = :$port" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)"
  [ -z "$pid" ] || [ "$pid" = 0 ] && pid="$ss_pid"

  # Directly kill recorded pid and listener pid; safe-pkill spares setsid children.
  for p in "$pid" "$ss_pid"; do
    if [ -n "$p" ] && [ "$p" -gt 1 ] 2>/dev/null; then
      kill "$p" 2>/dev/null || true
      kill -- "-$p" 2>/dev/null || true
    fi
  done
  "$WORKSPACE/bin/safe-pkill.sh" "http.server $port" >/dev/null 2>&1 || true
  "$WORKSPACE/bin/safe-pkill.sh" "vite --port $port" >/dev/null 2>&1 || true

  # Bounded poll until pid is dead and port stops responding.
  local deadline=$((SECONDS + 5))
  while [ "$SECONDS" -lt "$deadline" ]; do
    local alive=0
    for p in "$pid" "$ss_pid"; do
      [ -n "$p" ] && [ "$p" -gt 0 ] 2>/dev/null && kill -0 "$p" 2>/dev/null && alive=1
    done
    curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/" && alive=1
    [ "$alive" -eq 0 ] && break
    sleep 0.1 2>/dev/null || sleep 1
  done

  for p in "$pid" "$ss_pid"; do
    if [ -n "$p" ] && [ "$p" -gt 0 ] 2>/dev/null && kill -0 "$p" 2>/dev/null; then
      echo "ui-preview: failed to stop server on $port (pid $p still running)" >&2
      return 1
    fi
  done
  if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/"; then
    echo "ui-preview: failed to stop server on $port (port still listening)" >&2
    return 1
  fi

  rm -f "$state_file"
  echo "ui-preview: stopped $port"
}

cmd_list() {
  shopt -s nullglob
  local any=0
  for f in "$STATE_DIR"/*.json; do
    any=1
    local p; p="$(basename "$f" .json)"
    if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$p/"; then
      echo "  up    $(cat "$f")"
    else
      echo "  dead  $(cat "$f")   (stale record — $0 stop $p)"
    fi
  done
  [ "$any" = 1 ] || echo "  (nothing running)"
}

cmd_selftest() {
  # A skill that cannot fail is not a skill. Serve a real file, fetch it, stop.
  local tmp; tmp="$(mktemp -d)"
  printf '<!doctype html><title>ui-preview selftest</title><h1>ok</h1>\n' > "$tmp/probe page.html"
  echo "── ui-preview --selftest ──"
  local url rc=0 port="${UI_PREVIEW_SELFTEST_PORT:-8809}"
  url="$(cmd_serve "$tmp/probe page.html" --port "$port" 2>/dev/null)" || rc=1
  if [ "$rc" = 0 ] && [ "$url" = "http://127.0.0.1:$port/probe%20page.html" ]; then
    echo "  ok    spaces in the filename are URL-encoded"
  else
    echo "  FAIL  expected an encoded URL, got '${url:-}'"; rc=1
  fi
  if curl -s --max-time 5 "$url" | grep -q "ok"; then
    echo "  ok    the served URL actually returns the file"
  else
    echo "  FAIL  the URL did not serve the file"; rc=1
  fi
  cmd_stop "$port" >/dev/null 2>&1
  if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$port/"; then
    echo "  FAIL  still listening after stop"; rc=1
  else
    echo "  ok    stop actually frees the port"
  fi
  rm -rf "$tmp"
  [ "$rc" = 0 ] && echo "PASS  ui-preview serves, encodes, and tears down" \
                || echo "FAIL  ui-preview is broken"
  return "$rc"
}

case "${1:-}" in
  serve)    shift; cmd_serve "$@" ;;
  stop)     shift; cmd_stop "$@" || exit 1 ;;
  list)     shift; cmd_list ;;
  selftest) shift; cmd_selftest ;;
  *) echo "usage: ui-preview.sh {serve <path> [--port N]|stop <port>|stop --all|list|selftest}" >&2; exit 2 ;;
esac
