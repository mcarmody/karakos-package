#!/usr/bin/env bash
# Whether an agent works right now. Runs inside the virtual machine as the
# karakos user.
#   0  no agent has a turn running
#   1  one has
#   2  it cannot tell (no setup yet, or the agent server does not answer)
set -uo pipefail

APP_DIR="${KARAKOS_APP_DIR:-${HOME}/karakos}"
[ -f "${APP_DIR}/config/.env" ] || exit 2
command -v python3 >/dev/null 2>&1 || exit 2

# Python reads the token from the file, so that it is on no command line.
rc=0
python3 -I - "${APP_DIR}/config/.env" <<'PY' || rc=$?
import json
import sys
import urllib.parse
import urllib.request


def main():
    env = {}
    with open(sys.argv[1], encoding="utf-8") as handle:
        for line in handle:
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                env[key.strip()] = value.strip().strip("\"'")
    base = "http://127.0.0.1:%d" % int(env.get("AGENT_SERVER_PORT") or 18791)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path):
        request = urllib.request.Request(
            base + path, headers={"Authorization": "Bearer " + env.get("AGENT_SERVER_TOKEN", "")})
        with opener.open(request, timeout=5) as response:
            return json.load(response)

    for agent in get("/agents")["agents"]:
        for shard in agent.get("shards") or [{"id": agent["name"]}]:
            turn = get("/agents/%s/turn" % urllib.parse.quote(shard["id"], safe=""))
            if turn["running"]:
                return 1
    return 0


try:
    code = main()
except Exception:
    code = 2
sys.exit(code)
PY
case "$rc" in
    0|1) exit "$rc" ;;
    *) exit 2 ;;
esac
