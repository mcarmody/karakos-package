#!/usr/bin/env bash
# Folder requests, for the Karakos app outside the virtual machine. It calls this
# through `limactl shell`. Runs inside the machine as the karakos user.
#
#   requests --json          one JSON line: the requests that wait and the stops
#   settle ID allowed --name NAME --mount MOUNT --level look|change
#   settle ID refused
#   settle ID failed
#   stopped STOP_ID          the app took a "Stop sharing" over
#   address ADDRESS|none     where a request can be answered from another device
#
# Exit: 0 done, 3 unknown or finished request (or stop), 1 anything else.
#
# An agent in the machine can run this too. That changes only what a card says,
# never what is mounted: only the app outside the machine mounts a folder, and
# the tools and the dashboard list only what data/shared-folders.json holds.
set -uo pipefail

APP_DIR="${KARAKOS_APP_DIR:-${HOME}/karakos}"
if [ ! -f "${APP_DIR}/config/.env" ]; then
    echo "Karakos is not set up." >&2
    exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is not installed." >&2
    exit 1
fi

# Python reads the token from the file, so that it is on no command line.
rc=0
python3 -I - "${APP_DIR}/config/.env" "$@" <<'PY' || rc=$?
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

USAGE = ("usage: guest-folders.sh requests --json | settle ID allowed --name NAME "
         "--mount MOUNT --level look|change | settle ID refused | settle ID failed "
         "| stopped STOP_ID | address ADDRESS|none")


def fail(message, code=1):
    sys.stderr.write(message + "\n")
    sys.exit(code)


def parse(args):
    """(method, path, body) for one command line."""
    if args == ["requests", "--json"]:
        return "GET", "/folders/requests", None
    if len(args) == 2 and args[0] == "stopped":
        return "POST", "/folders/stops/%s/done" % ident(args[1]), {}
    if len(args) == 2 and args[0] == "address":
        # The server checks the address.
        return "POST", "/folders/address", {"address": None if args[1] == "none" else args[1]}
    if len(args) >= 3 and args[0] == "settle":
        state, rest = args[2], args[3:]
        body = {"state": state}
        if state == "allowed":
            options = dict(zip(rest[::2], rest[1::2]))
            if len(rest) != 6 or sorted(options) != ["--level", "--mount", "--name"]:
                fail(USAGE)
            body.update({key[2:]: value for key, value in options.items()})
        elif state not in ("refused", "failed") or rest:
            fail(USAGE)
        return "POST", "/folders/requests/%s/settle" % ident(args[1]), body
    fail(USAGE)


def ident(value):
    if not value or len(value) > 64 or any(c not in "0123456789abcdef" for c in value):
        fail("Unknown id.", 3)
    return value


def main():
    method, path, body = parse(sys.argv[2:])
    env = {}
    with open(sys.argv[1], encoding="utf-8") as handle:
        for line in handle:
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                env[key.strip()] = value.strip().strip("\"'")
    request = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (int(env.get("AGENT_SERVER_PORT") or 18791), path),
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + env.get("AGENT_SERVER_TOKEN", ""),
                 "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (404, 409) and method == "POST":
            fail("Unknown or finished request.", 3)
        try:
            message = str(json.load(error).get("error"))
        except Exception:
            message = "HTTP %d" % error.code
        fail("The agent server refused this: " + message)
    if method == "GET":
        print(json.dumps(answer, separators=(",", ":")))


try:
    main()
except SystemExit:
    raise
except Exception as error:
    # The name of the error only: its text could hold what was sent.
    fail("The agent server did not answer (%s)." % type(error).__name__)
PY
case "$rc" in
    0|3) exit "$rc" ;;
    *) exit 1 ;;
esac
