#!/usr/bin/env python3
"""A stand-in for bin/setup-server.py, to work on the pages without a machine.

    python3 wizard/dev/mock-server.py [--port 8790] [--fast] [--fail] [--filled]

Standard library only, and nothing leaves this computer: every connector answers
from this file. It enforces the contract's cookie, Host, header and
Content-Security-Policy rules, so a page that works here keeps to them.
Values that make it refuse: any secret containing "bad"; a bot token containing
"nointent"; the Claude code "wrong". Never type a real secret.
"""
import argparse, json, re, secrets, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent))
from schema import SECTIONS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIELDS = {f["key"]: f for s in SECTIONS for f in s["fields"]}
SECRET = {k for k, f in FIELDS.items() if f["type"] == "secret" or f.get("secret")}
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' https://cdn.discordapp.com; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".txt": "text/plain"}
STEPS = [("check", "Checking your answers"), ("config", "Writing the settings"), ("python", "Preparing the agents"), ("dashboard", "Building the dashboard"),
         ("services", "Starting Karakos"), ("health", "Waiting for the first health check")]
FILLED = {"system_name": "Hearth", "owner_name": "Maya", "timezone": "America/New_York", "location": "Port Ellery, Oregon", "claude_oauth_token": "example",
          "primary_model": "sonnet", "monitor_model": "haiku", "discord_bot_token": "example", "discord_bot_id": "1000000000000001", "discord_server_id": "1000000000000002",
          "channel_general": "1000000000000003", "channel_signals": "1000000000000004", "owner_discord_id": "1000000000000005",
          "assistant_voice": "warm", "change_rule": "ask",
          "cost_daily_limit": "25.00", "cost_monthly_limit": "500.00"}


class S:
    token = cookie = ""
    answers, channels = {}, []
    state = code = None
    joined, started, taken = False, 0.0, False
    args = None


def reset():
    S.token, S.cookie = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    S.answers = dict(FILLED) if S.args.filled else {}
    S.channels = [("1000000000000003", "general"), ("1000000000000006", "photos")]
    S.joined, S.started, S.taken, S.code, S.state = bool(S.args.filled), 0.0, False, None, None
    if S.args.filled:
        S.channels.append(("1000000000000004", "signals"))


def check_field(k, v):
    if k not in FIELDS or not v:
        return ""
    t = FIELDS[k]["type"]
    if t == "snowflake" and not re.fullmatch(r"\d{15,25}", v): return "A Discord ID is 15 to 25 digits."
    if t == "money" and not (re.fullmatch(r"\d+(\.\d+)?", v) and float(v) > 0): return "Type an amount above 0."
    if t == "int" and not v.isdigit(): return "Type a whole number."
    if t == "int" and k.endswith("port") and not 1 <= int(v) <= 65535: return "A port is a number from 1 to 65535."
    if t == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+", v): return "Type a full address, such as alex@example.com."
    if t == "url" and not re.match(r"https?://", v): return "Start the address with http:// or https://."
    if t == "timezone" and "/" not in v and v != "UTC": return "Choose a time zone from the list."
    return ""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def handle(self):
        try: super().handle()
        except (BrokenPipeError, ConnectionResetError): pass

    def send(self, code, body=b"", kind="application/json", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, text, code=400): self.send(code, {"ok": False, "message": text})

    def allowed(self, posting=False):
        port = S.args.port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"): return False
        if posting and self.headers.get("X-Karakos-Setup") != "1": return False
        return f"karakos_setup={S.cookie}" in (self.headers.get("Cookie") or "")

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; p = u.path
        if p == "/" and "t" in q:
            if not S.token or q["t"] != S.token: return self.send(302, extra=[("Location", "/")])
            S.token = ""
            return self.send(302, extra=[("Location", "/"), ("Set-Cookie", f"karakos_setup={S.cookie}; HttpOnly; SameSite=Strict; Path=/")])
        if p == "/dev/reset":
            reset(); return self.send(302, extra=[("Location", f"/?t={S.token}")])
        if p == "/dev/join": S.joined = True; return self.send(200, {"ok": True})
        if p == "/dev/page": return self.send(200, f"<title>Stand-in</title><p>This stands in for {q.get('for', 'the other site')}.</p>".encode(), "text/html")
        if p == "/dev/google":
            return self.send(200, f'<title>Stand-in for Google</title><a id="go" href="/oauth/google/callback?state={q.get("state", "")}&code=example">Allow</a>'.encode(), "text/html")
        if p == "/oauth/google/callback":
            good = S.state and q.get("state") == S.state; S.state = None
            if good: S.answers["google_refresh_token"] = "example"
            return self.send(302, extra=[("Location", f"/google.html?result={'ok' if good else 'failed'}")])
        if p.startswith("/api/"):
            if not self.allowed(): return self.send(401, {"error": "not signed in"})
            return self.api_get(p, q)
        path = (ROOT / (p.lstrip("/") or "index.html")).resolve()
        if ROOT not in path.parents or not path.is_file() or "dev" in path.relative_to(ROOT).parts: return self.send(404, {"error": "not found"})
        self.send(200, path.read_bytes(), TYPES.get(path.suffix, "application/octet-stream"))

    def api_get(self, p, q):
        if p == "/api/schema": return self.send(200, {"sections": SECTIONS})
        if p == "/api/answers": return self.send(200, {k: ({"set": True} if k in SECRET else v) for k, v in S.answers.items()})
        if p == "/api/discord/guilds":
            return self.send(200, [{"id": "1000000000000002", "name": "Home"}] if S.joined else [])
        if p == "/api/discord/channels": return self.send(200, [{"id": i, "name": n} for i, n in S.channels])
        if p == "/api/discord/owner": return self.send(200, {"id": "1000000000000005", "name": "Alex"})
        if p == "/api/claude/status": return self.send(200, {"signed_in": "claude_oauth_token" in S.answers})
        if p == "/api/ports": return self.send(200, {"ok": True, "dashboard_port": 3000, "taken": bool(S.args.port_taken)})
        if p == "/api/greeting":
            if S.args.no_greeting:
                return self.send(200, {"ok": True, "greeting": ""})
            return self.send(200, {"ok": True, "greeting": "Good evening, Maya. I am Hearth. Shall I start with the meals for this week?"})
        if p == "/api/install/events": return self.events()
        if p == "/api/install/result":
            total = len(STEPS) * (0.35 if S.args.fast else 3)
            if not S.started or time.time() - S.started < total or S.args.fail: return self.send(409, {"error": "not finished"})
            if S.taken: return self.send(410, {"error": "already shown"})
            S.taken = True
            failures = (
                ["Ledger was not made, because its Discord channel could not be created. Ask your assistant to add it later."]
                if S.args.extra_agent_failed else []
            )
            return self.send(200, {
                "dashboard_url": f"http://127.0.0.1:{S.answers.get('dashboard_port') or 3000}",
                "dashboard_password": "example-password-0000",
                "extra_agent_failures": failures,
            })
        self.send(404, {"error": "not found"})

    def events(self):
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "close")): self.send_header(k, v)
        self.end_headers(); self.close_connection = True
        gap = 0.35 if S.args.fast else 3
        def out(step, status, text):
            self.wfile.write(f"data: {json.dumps({'step': step, 'status': status, 'text': text})}\n\n".encode()); self.wfile.flush()
        try:
            for i, (step, text) in enumerate(STEPS):
                out(step, "running", text)
                while time.time() < S.started + gap * (i + 1): time.sleep(0.05)
                if S.args.fail and step == "dashboard": return out(step, "failed", "The dashboard could not be downloaded.")
                out(step, "done", text)
            time.sleep(1)
        except (BrokenPipeError, ConnectionResetError): pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.allowed(True): return self.send(401, {"error": "not signed in"})
        body, p, a = json.loads(raw or b"{}"), urlparse(self.path).path, S.answers
        if p == "/api/answers":
            errs = {}
            for k, v in body.items():
                if k not in FIELDS: errs[k] = "Unknown setting."; continue
                e = check_field(k, v)
                if e: errs[k] = e
                elif v: a[k] = v
                else: a.pop(k, None)
            return self.send(200, {"errors": errs})
        if p == "/api/discord/bot":
            t = a.get("discord_bot_token", "")
            if "bad" in t or not t: return self.refuse("Discord refused this token. Copy it again, or reset it and copy the new one.")
            time.sleep(0.3)
            return self.send(200, {"name": a.get("system_name", "Hearth"), "avatar_url": "", "bot_id": "1000000000000001", "invite_url": f"http://127.0.0.1:{S.args.port}/dev/page?for=Discord", "message_content_intent": "nointent" not in t})
        if p == "/api/discord/channels":
            made = (str(1000000000000100 + len(S.channels)), body["name"]); S.channels.append(made)
            return self.send(200, {"id": made[0], "name": made[1]})
        if p == "/api/claude/start": return self.send(200, {"url": f"http://127.0.0.1:{S.args.port}/dev/page?for=Claude"})
        if p == "/api/claude/code":
            if body.get("code") == "wrong": return self.refuse("Claude did not accept that code. Copy it again, all of it.")
            a["claude_oauth_token"] = "example"; return self.send(200, {"ok": True})
        if p == "/api/google/start":
            S.state = secrets.token_urlsafe(8); return self.send(200, {"url": f"http://127.0.0.1:{S.args.port}/dev/google?state={S.state}"})
        if p.startswith("/api/check/"):
            time.sleep(0.2 if S.args.fast else 1); name = p.rsplit("/", 1)[1]
            keys = {"mail": "mail_password", "calendar": "caldav_password", "home_assistant": "ha_token", "notify": "notify_url", "github": "github_token", "discord": "discord_bot_token"}
            if "bad" in a.get(keys.get(name, ""), ""):
                return self.send(200, {"ok": False, "message": {"mail": "Google refused the password. Use an app password, not your normal one."}.get(name, "The address did not accept this token."), "details": {}})
            say = {"mail": "Connected. 214 messages in the inbox.", "calendar": "Connected. 3 calendars found.", "home_assistant": "Connected. 48 devices found.", "notify": "A test message was sent. Look at your phone.", "github": "Connected. 2 repositories can be read.", "discord": "Connected. The bot can read and write in both channels."}
            return self.send(200, {"ok": True, "message": say.get(name, "Connected."), "details": {}})
        if p == "/api/install":
            S.started, S.taken = time.time(), False; return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--fast", action="store_true", help="short install steps"); ap.add_argument("--fail", action="store_true", help="the install fails"); ap.add_argument("--filled", action="store_true", help="start with the needed answers")
    ap.add_argument("--port-taken", action="store_true", help="report the dashboard port as already in use")
    ap.add_argument("--no-greeting", action="store_true", help="return no first-boot greeting")
    ap.add_argument("--extra-agent-failed", action="store_true", help="include one failed extra agent in the install result")
    S.args = ap.parse_args(); reset()
    print(f"http://127.0.0.1:{S.args.port}/dev/reset", flush=True)
    ThreadingHTTPServer(("127.0.0.1", S.args.port), H).serve_forever()
