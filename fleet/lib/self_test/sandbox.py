"""Layers 2 and 3 of the no-post guarantee: the env every probe subprocess gets, and
a tiny local forward proxy that refuses and records any non-LAN connection.

Layer 1 (execute almost nothing) is enforced by what probes.py / live.py are willing to run.
"""
import base64
import ipaddress
import os
import socket
import socketserver
import threading
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import hosts as _hosts  # noqa: E402

BLOCKED_HOST_MARKERS = ("discord.com", "discordapp.com", "discord.gg", "gmail", "googleapis.com",
                        "ntfy", "mail.google", "smtp")
LAN_NO_PROXY = f"localhost,127.0.0.1,::1,{_hosts.ip('pi')},{_hosts.ip('desktop')},{_hosts.lan_cidr()}"


def is_lan(host):
    host = (host or "").strip("[]").lower()
    if host in ("localhost", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def is_blocklisted(host):
    h = (host or "").lower()
    return any(m in h for m in BLOCKED_HOST_MARKERS)


class SelfTestProxy:
    """Forward proxy on 127.0.0.1. LAN targets are tunnelled; everything else is refused
    with 403 and recorded as (token, method, host, port, blocklisted)."""

    def __init__(self):
        self.attempts = []
        self._lock = threading.Lock()
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    outer._handle(self)
                except Exception:
                    pass

        class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, token):
        return "http://t%s:x@127.0.0.1:%d" % (token, self.port)

    def _record(self, token, method, host, port):
        with self._lock:
            self.attempts.append({"token": token, "method": method, "host": host, "port": port,
                                  "blocklisted": is_blocklisted(host)})

    def _handle(self, h):
        line = h.rfile.readline(65536).decode("latin-1").strip()
        if not line:
            return
        method, target, _ = (line.split(" ", 2) + ["", ""])[:3]
        token = None
        while True:
            hdr = h.rfile.readline(65536).decode("latin-1")
            if hdr in ("\r\n", "\n", ""):
                break
            if hdr.lower().startswith("proxy-authorization:"):
                try:
                    cred = base64.b64decode(hdr.split(None, 2)[2].strip()).decode()
                    token = cred.split(":", 1)[0].lstrip("t")
                except Exception:
                    pass
        if method.upper() == "CONNECT":
            host, _, port = target.rpartition(":")
            port = int(port or 443)
        else:
            from urllib.parse import urlsplit
            u = urlsplit(target)
            host, port = u.hostname or "", u.port or 80
        if not is_lan(host):
            self._record(token, method, host, port)
            h.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        if method.upper() != "CONNECT":
            h.wfile.write(b"HTTP/1.1 501 Not Implemented\r\nContent-Length: 0\r\n\r\n")
            return
        upstream = socket.create_connection((host, port), timeout=10)
        h.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        h.wfile.flush()
        _pipe(h.connection, upstream)


def _pipe(a, b):
    def pump(src, dst):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    t = threading.Thread(target=pump, args=(b, a), daemon=True)
    t.start()
    pump(a, b)
    t.join(2)


def probe_env(base, sendlog, proxy=None, token="0", extra=None):
    """The environment for one probe subprocess: kill switch on, sendlog set, proxy forced."""
    env = dict(base)
    env.pop("KARAKOS_SELF_TEST_POST", None)
    env["KARAKOS_SELF_TEST"] = "1"
    env["KARAKOS_SELF_TEST_SENDLOG"] = str(sendlog)
    if proxy is not None:
        url = proxy.url(token)
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
            env[k] = url
        env["NO_PROXY"] = env["no_proxy"] = LAN_NO_PROXY
    env.update(extra or {})
    return env
