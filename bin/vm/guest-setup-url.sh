#!/usr/bin/env bash
# Print a fresh address for the setup page. Runs inside the virtual machine as
# the karakos user. An address works once, so ask the running setup server for a
# new one over its private socket; the address file is the fallback.
set -euo pipefail

RUN_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
SOCKET="${RUN_DIR}/karakos-setup.sock"
URL_FILE="${RUN_DIR}/karakos-setup.url"

for _ in $(seq 1 "${KARAKOS_SETUP_WAIT:-20}"); do
    if [ -S "$SOCKET" ]; then
        # One line "url" in, one line with the address out.
        url="$(python3 - "$SOCKET" <<'PY' 2>/dev/null || true
import socket, sys
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(5)
    s.connect(sys.argv[1])
    s.sendall(b"url\n")
    print(s.makefile().readline().strip())
PY
)"
        [ -z "$url" ] || { printf '%s\n' "$url"; exit 0; }
    elif [ -s "$URL_FILE" ]; then
        head -n1 "$URL_FILE"
        exit 0
    fi
    sleep 1
done
echo "The setup server is not running." >&2
exit 1
