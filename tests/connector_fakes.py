"""Loopback fakes for the connector tests: IMAP and SMTP over plain sockets,
and a recording http.server. Nothing here leaves the machine."""
import imaplib
import json
import re
import smtplib
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import PACKAGE_ROOT

sys.path.insert(0, str(PACKAGE_ROOT / "lib"))


def _start(server):
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop(server):
    server.shutdown()
    server.server_close()


# ---------------------------------------------------------------- IMAP

class _ImapHandler(socketserver.StreamRequestHandler):
    def send(self, text):
        self.wfile.write(text.encode() if isinstance(text, str) else text)

    def handle(self):
        fake = self.server
        self.send("* OK fake IMAP ready\r\n")
        readonly = True
        while True:
            line = self.rfile.readline()
            if not line:
                return
            literal = None
            match = re.search(rb"\{(\d+)\}\r\n$", line)
            if match:
                self.send("+ go on\r\n")
                literal = self.rfile.read(int(match[1]))
                self.rfile.readline()
                line = line[:match.start()]
            tag, _, rest = line.decode().strip().partition(" ")
            fake.commands.append(rest)
            verb = rest.split(" ")[0].upper()
            if verb == "CAPABILITY":
                self.send("* CAPABILITY IMAP4rev1 SPECIAL-USE\r\n")
            elif verb == "LOGIN":
                if f'"{fake.password}"' not in rest:
                    self.send(f"{tag} NO bad login for {rest}\r\n")
                    continue
            elif verb == "LIST":
                for folder in fake.folders:
                    self.send(f"* LIST {folder}\r\n")
            elif verb in ("EXAMINE", "SELECT"):
                readonly = verb == "EXAMINE"
                self.send(f"* {len(fake.messages)} EXISTS\r\n")
            elif verb == "APPEND":
                fake.appended.append((rest, literal))
            elif verb == "LOGOUT":
                self.send(f"* BYE\r\n{tag} OK done\r\n")
                return
            elif rest.upper().startswith("UID SEARCH"):
                self.search(rest, literal)
            elif rest.upper().startswith("UID FETCH"):
                self.fetch(rest, readonly)
            self.send(f"{tag} OK done\r\n")

    def search(self, rest, literal):
        hits = []
        for uid, message in self.server.messages.items():
            raw = message["raw"].decode("utf-8", "replace").lower()
            wanted = [t.lower() for _, t in re.findall(r'(FROM|SUBJECT|TEXT) "([^"]*)"', rest)]
            if literal:
                wanted.append(literal.decode().lower())
            if all(w in raw for w in wanted) and not (
                    "UNSEEN" in rest and "\\Seen" in message["flags"]):
                hits.append(str(uid))
        self.send(f"* SEARCH {' '.join(hits)}\r\n")

    def fetch(self, rest, readonly):
        _, _, uids, items = rest.split(" ", 3)
        for seq, uid in enumerate((int(u) for u in uids.split(",")), 1):
            message = self.server.messages.get(uid)
            if not message:
                continue
            if "RFC822.SIZE" in items:
                self.send(f"* {seq} FETCH (UID {uid} RFC822.SIZE {len(message['raw'])})\r\n")
                continue
            if "BODY[" in items and not readonly:
                message["flags"].add("\\Seen")  # what a real server does without PEEK
            raw = message["raw"]
            if "HEADER.FIELDS" in items:
                raw = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
            self.send(f"* {seq} FETCH (UID {uid} BODY[] {{{len(raw)}}}\r\n")
            self.send(raw)
            self.send(f" FLAGS ({' '.join(sorted(message['flags']))}))\r\n")


def fake_imap(messages=None, password="app-pass"):
    server = _start(socketserver.ThreadingTCPServer(("127.0.0.1", 0), _ImapHandler))
    server.password = password
    server.commands, server.appended = [], []
    server.messages = {uid: {"raw": raw, "flags": set(flags)}
                       for uid, (raw, flags) in (messages or {}).items()}
    server.folders = ['(\\HasNoChildren) "/" "INBOX"',
                      '(\\HasNoChildren \\Drafts) "/" "[Mail]/Entw&APw-rfe"']
    return server


def imap_class(server, seen):
    """A plain-socket stand-in for IMAP4_SSL that records what it was asked."""
    class Plain(imaplib.IMAP4):
        def __init__(self, host, port, ssl_context=None, timeout=None):
            seen.append({"host": host, "port": port, "context": ssl_context, "timeout": timeout})
            super().__init__("127.0.0.1", server.server_address[1], timeout=timeout)
    return Plain


# ---------------------------------------------------------------- SMTP

class _SmtpHandler(socketserver.StreamRequestHandler):
    def send(self, text):
        self.wfile.write(text.encode())

    def handle(self):
        self.send("220 fake\r\n")
        while True:
            line = self.rfile.readline().decode()
            if not line:
                return
            self.server.commands.append(line.strip())
            verb = line.split(" ")[0].strip().upper()
            if verb == "EHLO":
                self.send("250-fake\r\n250 AUTH PLAIN\r\n")
            elif verb == "AUTH":
                self.send("235 ok\r\n" if self.server.accept else "535 no\r\n")
            elif verb == "DATA":
                self.send("354 go\r\n")
                body = []
                while (part := self.rfile.readline()) not in (b".\r\n", b""):
                    body.append(part)
                self.server.sent.append(b"".join(body))
                self.send("250 ok\r\n")
            elif verb == "QUIT":
                self.send("221 bye\r\n")
                return
            else:
                self.send("250 ok\r\n")


def fake_smtp():
    server = _start(socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SmtpHandler))
    server.commands, server.sent, server.accept = [], [], True
    return server


def smtp_classes(server, seen):
    """(SSL stand-in, STARTTLS stand-in)."""
    port = server.server_address[1]

    class Ssl(smtplib.SMTP):
        def __init__(self, host, port_, timeout=None, context=None):
            seen.append({"host": host, "port": port_, "context": context, "tls": "implicit"})
            super().__init__("127.0.0.1", port, local_hostname="localhost", timeout=timeout)

    class StartTls(smtplib.SMTP):
        def __init__(self, host, port_, timeout=None):
            seen.append({"host": host, "port": port_, "tls": "starttls"})
            super().__init__("127.0.0.1", port, local_hostname="localhost", timeout=timeout)

        def starttls(self, context=None):
            seen[-1]["context"] = context
            return 220, b"ok"

    return Ssl, StartTls


# ---------------------------------------------------------------- HTTP

def fake_http(route):
    """`route(method, path, headers, body)` -> (status, body[, headers]).
    A dict or list body is sent as JSON. Requests are kept in `.seen`."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.server.seen.append({"method": self.command, "path": self.path,
                                     "headers": dict(self.headers), "body": body})
            status, out, *extra = route(self.command, self.path, self.headers, body)
            if isinstance(out, (dict, list)):
                out = json.dumps(out)
            out = out.encode() if isinstance(out, str) else out
            self.send_response(status)
            for name, value in (extra[0] if extra else {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = do_PROPFIND = do_REPORT = handle_any

    server = _start(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
    server.seen = []
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    return server
