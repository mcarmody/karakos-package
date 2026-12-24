#!/usr/bin/env python3
"""cost-ledger-receiver.py - OTLP/HTTP (JSON) logs receiver for the cost ledger.

Claude Code exports a `claude_code.api_request` log event per API call when
CLAUDE_CODE_ENABLE_TELEMETRY=1, OTEL_LOGS_EXPORTER=otlp,
OTEL_EXPORTER_OTLP_PROTOCOL=http/json (config/cost-telemetry.conf). This
service accepts POST /v1/logs, keeps only api_request events, and appends one
row each to ~/.karakos/data/cost-ledger.db (lib/cost_ledger.py). Duplicate
request ids are ignored.

Runs as config/cost-ledger-receiver.service. Binds one LAN address,
never 0.0.0.0. It only ever writes cost rows, and stores
no identity fields (the exported user.email / account ids are never read).
Stdlib only.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent / "lib"))
import cost_ledger  # noqa: E402
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import hosts as _hosts  # noqa: E402

log = logging.getLogger("cost-ledger-receiver")
MAX_BODY = 8 * 1024 * 1024
_write_lock = threading.Lock()


def make_handler(db_file, host_map=None):
    host_map = host_map or {}
    class Handler(BaseHTTPRequestHandler):
        server_version = "cost-ledger/1"

        def log_message(self, fmt, *args):  # quiet; we log rows ourselves
            log.debug(fmt, *args)

        def _reply(self, code: int, obj: dict):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/healthz":
                return self._reply(200, {"ok": True, **cost_ledger.status(db_file)})
            self._reply(404, {"error": "not found"})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._reply(400, {"error": "bad length"})
            if n > MAX_BODY:
                return self._reply(413, {"error": "too large"})
            raw = self.rfile.read(n)
            if self.path in ("/v1/metrics", "/v1/traces"):
                return self._reply(200, {})            # accepted, discarded
            if self.path != "/v1/logs":
                return self._reply(404, {"error": "not found"})
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            if ctype != "application/json":
                return self._reply(415, {"error": "set OTEL_EXPORTER_OTLP_PROTOCOL=http/json"})
            try:
                if self.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                payload = json.loads(raw)
            except Exception:
                return self._reply(400, {"error": "bad payload"})
            try:
                ip = self.client_address[0]
                rows = cost_ledger.parse_otlp_logs(payload, host_map.get(ip, ip))
                if rows:
                    with _write_lock:
                        conn = cost_ledger.connect(db_file)
                        try:
                            added = cost_ledger.insert_rows(conn, rows)
                        finally:
                            conn.close()
                    log.info("api_request events=%d new=%d", len(rows), added)
            except Exception:
                log.exception("ledger write failed")
                return self._reply(500, {"error": "write failed"})   # exporter retries
            self._reply(200, {"partialSuccess": {}})

    return Handler


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bind", default=_hosts.ip('pi'), help="LAN address to bind (never 0.0.0.0)")
    ap.add_argument("--port", type=int, default=4318)
    ap.add_argument("--db", default=None, help="ledger path (default ~/.karakos/data/cost-ledger.db)")
    ap.add_argument("--host-map", default="", help="ip=name,ip=name: name for senders that set no karakos.host "
                    "(e.g. 192.0.2.10=desktop-wsl)")
    a = ap.parse_args(argv)
    host_map = dict(kv.split("=", 1) for kv in a.host_map.split(",") if "=" in kv)
    if a.bind in ("0.0.0.0", "::", ""):
        ap.error("refusing to bind a wildcard address; pass the LAN address")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    db_file = Path(a.db) if a.db else cost_ledger.db_path()
    cost_ledger.connect(db_file).close()
    srv = ThreadingHTTPServer((a.bind, a.port), make_handler(db_file, host_map))
    log.info("listening on %s:%d, ledger %s", a.bind, a.port, db_file)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
