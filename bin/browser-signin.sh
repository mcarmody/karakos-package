#!/usr/bin/env bash
# browser-signin.sh: turn the browser sign-in service (browser/) on and off.
# docs/SECRETS.md, "Letting an agent sign in". Off by default.
#
# Native installs, as `bin/karakos browser <command>`:
#   install   install the service's dependency, fetch the browser image, write the systemd user unit
#   start     start the browser container and the service
#   stop      stop both; they stay stopped until the next start
#   status    say what is running (exit 0 only when all of it is)
# In the container (bin/entrypoint.sh and supervisord):
#   supervisor-conf DIR   write the supervisord program when the `browser` profile is on
#   run                   run the service
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/paths.sh"

ROOT="$WORKSPACE_ROOT"
ENV_FILE="$ROOT/config/.env"
COMPOSE_FILE="${KARAKOS_COMPOSE_FILE:-$ROOT/config/docker-compose.yml}"
DOCKER="${KARAKOS_DOCKER:-docker}"
UNIT=karakos-browser-signin.service
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
PYTHON="$ROOT/.venv/bin/python"

usage() { sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }
die() { echo "karakos browser: $*" >&2; exit 1; }
say() { echo "==> $*"; }

# A value from config/.env (parsed, never sourced): the last assignment wins.
env_value() {
  [ -f "$ENV_FILE" ] || return 0
  sed -n "s/^[[:space:]]*$1=//p" "$ENV_FILE" | tail -n1 | tr -d "\"' \r"
}

set_env_value() {  # name value
  if grep -q "^$1=" "$ENV_FILE"; then
    sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
  else
    [ -z "$(tail -c1 "$ENV_FILE")" ] || echo >>"$ENV_FILE"
    printf '%s=%s\n' "$1" "$2" >>"$ENV_FILE"
  fi
}

# Why Docker cannot be used, or nothing when it can.
docker_problem() {
  if ! command -v "$DOCKER" >/dev/null 2>&1; then
    echo "Docker is not installed. The browser runs as a container: install Docker, then run this again."
  elif ! "$DOCKER" info >/dev/null 2>&1; then
    echo "Docker is installed but does not answer. Is it running, and may this user use it?"
  elif ! "$DOCKER" compose version >/dev/null 2>&1; then
    echo "Docker is missing the compose plugin (docker compose). Install it, then run this again."
  fi
}

need_docker() {
  local why
  why="$(docker_problem)"
  [ -z "$why" ] || die "$why"
}

need_native() {
  [ -f "$ENV_FILE" ] || die "no $ENV_FILE; run ./setup.sh --native first"
  [ -x "$PYTHON" ] || die "this is for native installs (bin/native-install.sh). With Docker, add \
COMPOSE_PROFILES=browser to config/.env and run: docker compose -f config/docker-compose.yml --env-file config/.env up -d"
}

dc() { "$DOCKER" compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile browser "$@"; }

service_port() {
  local url port
  url="$(env_value LOGINS_BROWSER_URL)"
  port="$(printf '%s' "$url" | sed -n 's|^[a-z]*://[^/]*:\([0-9]*\).*|\1|p')"
  echo "${port:-3030}"
}

service_answers() {
  curl -sf -m 3 "http://127.0.0.1:$(service_port)/relay/fill/progress?errand_id=status" >/dev/null 2>&1
}

cmd_install() {
  need_docker
  need_native
  command -v node >/dev/null && command -v npm >/dev/null || die "node and npm are needed"
  command -v systemctl >/dev/null || die "systemctl not found; native mode needs systemd"
  say "Installing the service's dependency"
  (cd "$ROOT/browser" && npm ci --omit=dev --no-audit --no-fund)
  say "Fetching the browser image"
  dc pull steel
  set_env_value KARAKOS_BROWSER 1
  say "Writing the systemd user unit"
  "$PYTHON" "$ROOT/lib/native_units.py" --home "$ROOT" --python "$PYTHON" --out "$UNIT_DIR" >/dev/null
  systemctl --user daemon-reload
  say "Installed. Start it with: bin/karakos browser start"
}

cmd_start() {
  need_docker
  need_native
  [ "$(env_value KARAKOS_BROWSER)" = 1 ] && [ -f "$UNIT_DIR/$UNIT" ] || die "not installed; run: bin/karakos browser install"
  say "Starting the browser container"
  dc up -d steel
  say "Starting the sign-in service"
  systemctl --user enable "$UNIT" >/dev/null
  systemctl --user restart "$UNIT"
  for _ in $(seq 1 20); do
    service_answers && { say "Running. The dashboard now offers Try on /logins."; return 0; }
    sleep 0.5
  done
  die "the service does not answer; see: journalctl --user -u $UNIT"
}

cmd_stop() {
  need_native
  if [ -f "$UNIT_DIR/$UNIT" ]; then
    say "Stopping the sign-in service"
    systemctl --user disable --now "$UNIT" >/dev/null 2>&1 || true
  fi
  need_docker
  say "Stopping the browser container"
  dc stop steel
}

cmd_status() {
  local ok=0 why state
  why="$(docker_problem)"
  if [ -n "$why" ]; then
    echo "docker:    $why"
    ok=1
  else
    echo "docker:    ok"
    state="$("$DOCKER" inspect -f '{{.State.Status}}' "${STEEL_CONTAINER:-karakos-steel}" 2>/dev/null || true)"
    echo "browser:   ${state:-not created}"
    [ "$state" = running ] || ok=1
  fi
  if [ "$(env_value KARAKOS_BROWSER)" != 1 ]; then
    echo "installed: no (bin/karakos browser install)"
    return 1
  fi
  state="$(systemctl --user is-active "$UNIT" 2>/dev/null || true)"
  echo "service:   ${state:-unknown}"
  [ "$state" = active ] || ok=1
  if service_answers; then
    echo "answers:   yes, on 127.0.0.1:$(service_port)"
  else
    echo "answers:   no"
    ok=1
  fi
  return "$ok"
}

# ---- container ---------------------------------------------------------------

container_enabled() {
  [ "${KARAKOS_BROWSER:-}" = 1 ] && return 0
  case ",${COMPOSE_PROFILES:-}," in *,browser,*) return 0 ;; esac
  return 1
}

cmd_supervisor_conf() {
  local dir="${1:?supervisor-conf needs a directory}"
  mkdir -p "$dir"
  rm -f "$dir/browser-signin.conf"
  # One file always matches the include, so supervisord does not warn when the feature is off.
  echo "; written by bin/browser-signin.sh" >"$dir/empty.conf"
  container_enabled || return 0
  cat >"$dir/browser-signin.conf" <<CONF
[program:browser-signin]
command=bash $ROOT/bin/browser-signin.sh run
directory=$ROOT
autostart=true
autorestart=true
; A service that cannot start (DEBUG=pw:, say) is given up on after the retries, not looped.
startsecs=2
startretries=3
stopsignal=TERM
stopwaitsecs=10
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
stderr_logfile=/dev/stderr
stderr_logfile_maxbytes=0
CONF
}

cmd_run() {
  # The browser container, by its compose service name.
  export BROWSER_CDP_URL="${BROWSER_CDP_URL:-ws://steel:3000/}"
  exec node "$ROOT/browser/server.mjs"
}

case "${1:-}" in
  install) cmd_install ;;
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  status)  cmd_status ;;
  supervisor-conf) shift; cmd_supervisor_conf "$@" ;;
  run)     cmd_run ;;
  -h|--help) usage ;;
  *) usage >&2; exit 2 ;;
esac
