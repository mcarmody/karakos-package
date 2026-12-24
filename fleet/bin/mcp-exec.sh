#!/bin/bash
# mcp-exec.sh <server-name> — host-aware MCP stdio dispatcher.
#
# Part of the desktop leg migration (specs/2026-08-31-persistent-agent-
# desktop-migration.md). A migrated agent leg's .mcp.json points every
# stdio server at this script instead of the real command. On the Pi it
# execs the server directly, so behavior is byte-identical to the old
# config. On any other host (the desktop leg) it tunnels stdio over ssh
# back to the Pi and runs the server there — MCP is stdio, ssh is a stdio
# pipe, nothing else needed.
#
# Three host classes since NOSTOS (specs/2026-09-02-nostos-mac-shard.md B):
#   pi       — exec the server from the canonical config.
#   desktop  — tunnel to the Pi (playwright natively when installed).
#   roaming  — a laptop shard (NOSTOS_HOST=mac|deck, or a Darwin/SteamOS
#              uname). HOME (bin/nostos-reach.sh): tunnel, as the desktop.
#              Not HOME: amos-tools runs LOCALLY in lite mode
#              (AMOS_TOOLS_LITE=1 — mcp/amos-tools-server.py registers only
#              tools with no Pi dependency); home-only servers (such as
#              playwright when not installed here) get
#              bin/nostos-offline-mcp.py, which answers every call with
#              "sensor offline: prime unreachable" instead of hanging.
#
# The canonical server registry stays in agents/amos/.mcp.json — this
# script READS that file rather than duplicating command lines, so there
# is exactly one place a server's launch command lives.
#
# bash 3.2-compatible on purpose (macOS ships nothing newer): no mapfile,
# no associative arrays, no ${var,,}.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/hosts.sh"

# --which <server-name> answers "where would this server run?" without running
# it: `pi` on the Pi, `local` if this host has a native override below,
# `offline` for a roaming shard's home-only server while not HOME, else
# `tunnel`. Added 2026-09-01 so the leg tunnel watchdog can know how many ssh
# tunnels a leg SHOULD have without re-deriving the override rules in a second
# file that would silently drift from these (taskboard 2457104c).
WHICH=0
if [ "${1:-}" = --which ]; then WHICH=1; shift; fi

NAME=${1:?usage: mcp-exec.sh [--which] <server-name>}
# TARTARUS 2026-09-05: the home host (where the data and canonical config live)
# is the desktop now. The "pi" class means "run the server directly here".
PI_HOSTNAME=${KARAKOS_HOME_HOSTNAME:-$(python3 "${KARAKOS_CORE:-$KARAKOS_HOME}/lib/hosts.py" hostname desktop 2>/dev/null || true)}
# This checkout's root (the Pi's is ~/.karakos/workspace; a
# roaming shard's is its own $HOME/.karakos/workspace clone).
HERE=$(cd "$(dirname "$0")/.." && pwd)
CANON=${MCP_EXEC_CANON:-$HERE/projects/pty-supervisor/agents/amos/.mcp.json}
PI_CANON=$KARAKOS_HOME/projects/pty-supervisor/agents/amos/.mcp.json

# --- host class -------------------------------------------------------------
host_class() {
  # MCP_EXEC_HOSTNAME: tests only — lets the roaming branch be exercised on
  # the Pi itself without lying to hostname(1).
  H="${MCP_EXEC_HOSTNAME:-$(uname -n)}"
  if [ "$H" = "$PI_HOSTNAME" ]; then echo pi; return; fi
  # The physical Pi is not "home" for bulk compute, but amos-tools' data is
  # native to that host. A hive leg genuinely running on the Pi was falling
  # into the "desktop" branch below (data/shards.json can name the wrong host)
  # and tunnel_home()-ing to NOSTOS_PI_SSH_ALIAS, an alias that does not resolve
  # there. That fails outright and would take down every amos-tools tool
  # (memory included) for that leg on its next MCP-server respawn. Treat the
  # real Pi as native for amos-tools until its data is migrated.
  if [ "$H" = "$(karakos_host_name pi)" ]; then echo pi; return; fi
  case "${NOSTOS_HOST:-}" in
    mac|deck) echo roaming; return ;;
  esac
  case "$(uname -s 2>/dev/null)" in
    Darwin) echo roaming; return ;;
  esac
  if [ -r /etc/os-release ] && grep -qi '^ID=steamos' /etc/os-release 2>/dev/null; then
    echo roaming; return
  fi
  echo desktop
}
CLASS=$(host_class)

# --- native playwright (desktop and roaming alike) --------------------------
playwright_local() {
  for d in /usr/lib/node_modules /usr/local/lib/node_modules "$HOME/.nvm/versions/node"/*/lib/node_modules; do
    if [ -f "$d/@playwright/mcp/cli.js" ]; then echo "$d/@playwright/mcp/cli.js"; return 0; fi
  done
  return 1
}

# --- tunnel home (desktop, and roaming while HOME) --------------------------
tunnel_home() {
  # Remote leg: hop home. BatchMode so a missing key fails fast instead of
  # hanging the MCP handshake; keepalives so a dropped link dies visibly
  # and claude reports the server down rather than wedging.
  # Forward the per-agent graph namespace across the hop. ssh does not carry
  # the environment (no SendEnv/AcceptEnv configured, and adding some would be
  # a global sshd change), so a var set in a leg's .mcp.json `env` or its
  # spawn_env reaches THIS script and then evaporates — which for
  # KARAKOS_PRIVATE_GRAPH means the agent silently writes its memories into
  # the shared household graph instead of its own. Explicit, allowlisted, and
  # empty for every leg that does not set them (telchar is the only one today).
  # AMOS_TOOLS_ONLY (2026-09-03): the same hop for the tool allowlist that keeps
  # Telchar's 64k model under its context window; see mcp/amos-tools-server.py.
  # HIVE_IDENTITY (2026-09-19): lib/hive_call.py defaults from_agent to "amos" when it is absent, so every hive_call from a NOSTOS leg was attributed to prime and a call TO prime was refused as a self-call (amos-deck, 2026-09-18). The supervisor sets it per tmux session; it never crossed this ssh hop.
  FWD=""
  for v in KARAKOS_PRIVATE_GRAPH KARAKOS_SHARED_GRAPH AMOS_TOOLS_ONLY BUILD_INITIATOR HIVE_IDENTITY; do
    eval "val=\${$v:-}"
    [ -n "$val" ] && FWD="$FWD $v=$(printf %q "$val")"
  done
  REMOTE_CMD="$(karakos_host_workspace pi)/bin/mcp-exec.sh $(printf %q "$NAME")"
  [ -n "$FWD" ] && REMOTE_CMD="env$FWD $REMOTE_CMD"
  exec ssh -o BatchMode=yes -o ConnectTimeout=10 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    "${NOSTOS_PI_SSH_ALIAS:-pi}" "$REMOTE_CMD"
}

if [ "$CLASS" = desktop ]; then
  # Desktop-local overrides: servers with no Pi-side data dependency run
  # natively here when their binaries exist, to keep relaying to the Pi to a
  # minimum.
  # Falls through to the tunnel when the local install is absent, so a
  # fresh host still works before its bootstrap finishes.
  if [ "$NAME" = playwright ] && PW=$(playwright_local); then
    [ "$WHICH" = 1 ] && { echo local; exit 0; }
    exec node "$PW" --headless --browser chromium \
      --timeout-action 60000 --timeout-navigation 60000 --isolated
  fi
  [ "$WHICH" = 1 ] && { echo tunnel; exit 0; }
  tunnel_home
fi

if [ "$CLASS" = roaming ]; then
  REACH=$(sh "$HERE/bin/nostos-reach.sh" --cached 15 2>/dev/null || true)
  if [ "$REACH" = HOME ]; then
    if [ "$NAME" = playwright ] && PW=$(playwright_local); then
      [ "$WHICH" = 1 ] && { echo local; exit 0; }
      exec node "$PW" --headless --browser chromium \
        --timeout-action 60000 --timeout-navigation 60000 --isolated
    fi
    [ "$WHICH" = 1 ] && { echo tunnel; exit 0; }
    tunnel_home
  fi
  # Not HOME. The venv python when the shard has one, else whatever python3
  # is on PATH (macOS 14 system python is 3.9 — the lite server is written
  # for it).
  PY=${NOSTOS_PYTHON:-}
  if [ -z "$PY" ]; then
    for cand in "$HOME/.karakos/venvs/amos-mac/bin/python3" "$HOME/.karakos/venvs/amos-deck/bin/python3"; do
      [ -x "$cand" ] && { PY=$cand; break; }
    done
    [ -z "$PY" ] && PY=python3
  fi
  case "$NAME" in
    amos-tools)
      [ "$WHICH" = 1 ] && { echo local; exit 0; }
      export AMOS_TOOLS_LITE=1
      export AMOS_WORKSPACE="$HERE"
      exec "$PY" "$HERE/mcp/amos-tools-server.py"
      ;;
    playwright)
      if PW=$(playwright_local); then
        [ "$WHICH" = 1 ] && { echo local; exit 0; }
        exec node "$PW" --headless --browser chromium \
          --timeout-action 60000 --timeout-navigation 60000 --isolated
      fi
      [ "$WHICH" = 1 ] && { echo offline; exit 0; }
      exec "$PY" "$HERE/bin/nostos-offline-mcp.py" "$NAME"
      ;;
    *)
      # Other servers that only exist on the Pi.
      [ "$WHICH" = 1 ] && { echo offline; exit 0; }
      exec "$PY" "$HERE/bin/nostos-offline-mcp.py" "$NAME"
      ;;
  esac
fi

[ "$WHICH" = 1 ] && { echo pi; exit 0; }

# On the Pi: resolve the server from the canonical config and exec it.
# NOTE: the resolver must NOT read the script from stdin (python3 - <<heredoc)
# — stdin IS the MCP stream, and a heredoc would consume it, handing the
# server an instant EOF. Caught by the first live tunnel test 2026-08-31.
[ -r "$CANON" ] || CANON=$PI_CANON
exec python3 -c '
import json, os, sys
name, canon = sys.argv[1], sys.argv[2]
cfg = json.load(open(canon))["mcpServers"]
if name not in cfg:
    sys.stderr.write("mcp-exec: no server %r in %s\n" % (name, canon))
    sys.exit(2)
s = cfg[name]
if s.get("type") == "http":
    sys.stderr.write("mcp-exec: %r is an http server; claude talks to it directly\n" % name)
    sys.exit(2)
env = dict(os.environ)
env.update(s.get("env") or {})
argv = [s["command"]] + list(s.get("args") or [])
# ATTERCOP #1898: one canonical file, two Chromium layouts (the desktop has
# chrome-linux64/, the Pi has chrome-linux/). When --executable-path names a
# file that is missing on THIS host, swap in the sibling layout, then the
# system chromium, rather than exec a server that cannot launch a browser.
if "--executable-path" in argv[:-1]:
    i = argv.index("--executable-path") + 1
    want = argv[i]
    if not os.path.isfile(want):
        cands = [want.replace("/chrome-linux64/", "/chrome-linux/"),
                 want.replace("/chrome-linux/", "/chrome-linux64/"),
                 "/usr/bin/chromium", "/usr/bin/chromium-browser"]
        for c in cands:
            if c != want and os.path.isfile(c) and os.access(c, os.X_OK):
                argv[i] = c
                break
if os.environ.get("MCP_EXEC_DRYRUN"):  # tests only: print the resolved argv
    print(json.dumps(argv))
    sys.exit(0)
os.execvpe(argv[0], argv, env)
' "$NAME" "$CANON"
