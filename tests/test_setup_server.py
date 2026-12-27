"""bin/setup-server.py: the page session, the answers, the sign-ins and the
installation. Everything runs on loopback with a fake `claude` and fake
services; no test reaches the internet or runs the real setup.sh."""
import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

import aiohttp
import pytest

from conftest import PACKAGE_ROOT, import_script
from connector_fakes import fake_http, stop

sys.path.insert(0, str(PACKAGE_ROOT / "lib"))

import connectors  # noqa: E402
import settings_schema as schema  # noqa: E402
from connectors import discord, google as google_api  # noqa: E402
from setup_server import app as setup_app, claude as claude_signin, install  # noqa: E402

FAKE_CLAUDE = PACKAGE_ROOT / "tests" / "fake_setup_token.py"
FAKE_TOKEN = "sk-" + "ant-oat01-" + "FaKe0123456789_-" * 5 + "AA"  # what the fake prints
SECRET_KEYS = [f.key for f in schema.iter_fields() if schema.is_secret(f)]
CANARIES = {k: f"canary-{k.replace('_', '-')}-7f3a9c" for k in SECRET_KEYS}
CANARIES["calendar_links"] = ("https://calendar.example.com/canary-one-7f3a9c.ics\n"
                              "https://calendar.example.com/canary-two-7f3a9c.ics")
BOT_TOKEN = "bot-token"
REQUIRED = {
    "system_name": "Hearth", "owner_name": "Alex", "claude_oauth_token": "claude-token-example",
    "discord_bot_token": "discord-token-example", "discord_bot_id": "1000000000000001",
    "discord_server_id": "1000000000000002", "channel_general": "1000000000000003",
    "channel_signals": "1000000000000004", "owner_discord_id": "1000000000000005",
}

# A stand-in setup.sh: records how it was called, says what setup.sh says, and
# on request fails while printing every secret it was given.
FAKE_SETUP = r"""#!/usr/bin/env bash
set -eu
printf '%s\n' "$@" > "$FAKE_DIR/argv"
stat -c '%a' "$3" > "$FAKE_DIR/answers-mode"
cp "$3" "$FAKE_DIR/answers-seen.json"
echo -e '\033[0;32m==>\033[0m Loaded answers'
echo '{"claude_oauth_token":"left-behind"}' > .setup-state.json
echo '==> Prerequisites OK'
mkdir -p config
printf 'DASHBOARD_PASSWORD=dash-pass-example+/==\nAGENT_SERVER_TOKEN=krkos_generated_0123456789\nDASHBOARD_PORT=3111\n' > config/.env
echo 'agents: {}' > config/agents.yaml
while [ -e "$FAKE_DIR/hold" ]; do sleep 0.05; done
echo '==> Native install (no Docker): venv, dashboard, systemd user units...'
echo '==> Python environment (.venv)'
echo '==> Dashboard build'
if [ -e "$FAKE_DIR/fail" ]; then
    python3 - "$3" <<'PY'
import json, shlex, sys, urllib.parse
for key, value in json.load(open(sys.argv[1])).items():
    for line in value.split("\n"):
        print(f"npm ERR! {key} was {line}")
        print(f"url encoded: {urllib.parse.quote(line, safe='')}")
    print("as json: " + json.dumps(value))
    print("joined: " + "|".join(value.split("\n")))
    print("shell quoted: " + shlex.quote(value))
PY
    echo 'the dashboard password is dash-pass-example+/== and krkos_generated_0123456789'
    printf 'a progress line\rnpm ERR! last words\n'
    printf 'Authorization: Bearer abcdefghijklmnopqrstuvwxyz\n'
    exit 1
fi
rm -f .setup-state.json
echo '==> systemd user units'
echo '==> Started.'
"""


async def healthy(env):
    return True


class Site:
    """A server on a free port over temporary folders, and a browser for it."""

    def __init__(self, tmp_path: Path, **config):
        self.tmp = tmp_path
        self.app_dir = tmp_path / "app"
        self.app_dir.mkdir(exist_ok=True)
        if not (self.app_dir / "wizard").exists():
            (self.app_dir / "wizard").symlink_to(PACKAGE_ROOT / "wizard")
        self.fake_dir = tmp_path / "fake"
        self.fake_dir.mkdir(exist_ok=True)
        setup = self.app_dir / "setup.sh"
        setup.write_text(FAKE_SETUP)
        setup.chmod(0o755)
        self.config_dir = tmp_path / "home" / ".config" / "karakos-setup"
        self.config_dir.parent.mkdir(parents=True, exist_ok=True)
        # A Unix socket's path is limited to about 100 characters.
        self.runtime = Path(tempfile.mkdtemp(prefix="ks-"))
        config.setdefault("claude_command", [sys.executable, str(FAKE_CLAUDE), "setup-token"])
        config.setdefault("health", healthy)
        config.setdefault("claude_step_timeout", 20)
        self.config = setup_app.Config(app_dir=self.app_dir, config_dir=self.config_dir,
                                       runtime_dir=self.runtime, port=0, **config)

    async def __aenter__(self):
        os.environ["FAKE_DIR"] = str(self.fake_dir)
        self.server = setup_app.SetupServer(self.config)
        await self.server.start()
        self.base = f"http://127.0.0.1:{self.server.port}"
        self.http = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        return self

    async def __aexit__(self, *exc):
        await self.http.close()
        await self.server.stop()
        shutil.rmtree(self.runtime, ignore_errors=True)
        os.environ.pop("FAKE_DIR", None)

    def address(self) -> str:
        return self.server.url_file.read_text().strip()

    async def sign_in(self):
        async with self.http.get(self.address(), allow_redirects=False) as r:
            assert r.status == 302 and r.headers["Location"] == "/"
        return self

    async def get(self, path, **kw):
        async with self.http.get(self.base + path, allow_redirects=False, **kw) as r:
            return r.status, await r.read(), r.headers

    async def json(self, path, body=None, method=None, headers=None, expect=200):
        method = method or ("GET" if body is None else "POST")
        if headers is None:
            headers = {"X-Karakos-Setup": "1"} if method == "POST" else {}
        async with self.http.request(method, self.base + path, json=body, headers=headers,
                                     allow_redirects=False) as r:
            text = await r.text()
            assert r.status == expect, f"{method} {path}: {r.status} {text}"
            return json.loads(text)

    async def save(self, values):
        return (await self.json("/api/answers", values))["errors"]

    async def events(self):
        """Every event until the stream ends."""
        async with self.http.get(self.base + "/api/install/events") as r:
            assert r.status == 200 and r.headers["Content-Type"] == "text/event-stream"
            text = (await asyncio.wait_for(r.read(), 30)).decode()
        return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def run(tmp_path, body, **config):
    async def go():
        async with Site(tmp_path, **config) as site:
            await body(site)

    asyncio.run(go())


def every_file(folder: Path) -> str:
    return "".join(p.read_text(errors="replace") for p in folder.rglob("*")
                   if p.is_file() and not p.is_symlink())


def raw_get(port: int, target: str, host: str = None, cookie: str = "") -> bytes:
    """One request with the path sent exactly as written."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        head = f"GET {target} HTTP/1.1\r\nHost: {host or f'127.0.0.1:{port}'}\r\n"
        if cookie:
            head += f"Cookie: {cookie}\r\n"
        sock.sendall((head + "Connection: close\r\n\r\n").encode())
        out = b""
        while chunk := sock.recv(65536):
            out += chunk
    return out


def api_routes(server) -> list:
    out = []
    for route in server.build_app().router.routes():
        path = route.resource.canonical
        if path.startswith("/api/"):
            out.append((route.method, path.replace("{name}", "mail")))
    return out


# ---------------------------------------------------------------- the page session

def test_listens_on_loopback_only_and_keeps_its_files_private(tmp_path):
    async def body(site):
        assert [a[0] for a in site.server._runner.addresses] == ["127.0.0.1"]
        assert stat.S_IMODE(site.server.url_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(site.server.socket_path.stat().st_mode) == 0o600
        url = urllib.parse.urlsplit(site.address())
        assert url.netloc == f"127.0.0.1:{site.server.port}" and url.path == "/"
        assert len(urllib.parse.parse_qs(url.query)["t"][0]) >= 32

    run(tmp_path, body)


def test_no_cookie_no_api(tmp_path):
    async def body(site):
        routes = api_routes(site.server)
        assert len(routes) >= 14
        for method, path in routes:
            await site.json(path, {} if method == "POST" else None, method=method, expect=401)
        forged = f"karakos_setup={'x' * 43}"
        reply = await asyncio.to_thread(raw_get, site.server.port, "/api/answers", None, forged)
        assert reply.startswith(b"HTTP/1.1 401")
        # The pages themselves need no cookie.
        for path in ("/", "/index.html", "/google.html", "/js/app.js", "/style.css"):
            status, content, _ = await site.get(path)
            assert status == 200 and content, path

    run(tmp_path, body)


def test_the_start_token_sets_a_strict_cookie(tmp_path):
    async def body(site):
        async with site.http.get(site.address(), allow_redirects=False) as r:
            cookie = r.headers["Set-Cookie"]
        for part in ("karakos_setup=", "HttpOnly", "SameSite=Strict", "Path=/"):
            assert part in cookie
        assert await site.json("/api/answers") == {}

    run(tmp_path, body)


def test_wrong_and_used_start_tokens_give_nothing(tmp_path):
    async def body(site):
        for bad in ("/?t=wrong", "/?t=", "/?t=%C3%A9"):
            status, _, headers = await site.get(bad)
            assert status == 302 and "Set-Cookie" not in headers, bad
        await site.json("/api/answers", expect=401)
        address = site.address()
        await site.sign_in()
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as other:
            async with other.get(address, allow_redirects=False) as r:
                assert r.status == 302 and "Set-Cookie" not in r.headers
            async with other.get(site.base + "/api/answers") as r:
                assert r.status == 401

    run(tmp_path, body)


def test_wrong_host_is_refused_everywhere(tmp_path):
    async def body(site):
        port = site.server.port
        token = urllib.parse.urlsplit(site.address()).query
        for host in ("example.com", f"example.com:{port}", "127.0.0.1", "127.0.0.1:1",
                     f"127.0.0.1.example.com:{port}"):
            for target in (f"/?{token}", "/", "/api/answers", "/oauth/google/callback"):
                reply = await asyncio.to_thread(raw_get, port, target, host)
                assert reply.startswith(b"HTTP/1.1 403"), (host, target)
                assert b"Set-Cookie" not in reply
        ok = await asyncio.to_thread(raw_get, port, "/", f"localhost:{port}")
        assert ok.startswith(b"HTTP/1.1 200")
        await site.sign_in()  # the refused requests did not use up the token

    run(tmp_path, body)


def test_post_needs_the_setup_header(tmp_path):
    async def body(site):
        await site.sign_in()
        for headers in ({}, {"X-Karakos-Setup": "0"}):
            await site.json("/api/answers", {"owner_name": "Alex"}, headers=headers, expect=403)
            for method, path in api_routes(site.server):
                if method == "POST":
                    await site.json(path, {}, headers=headers, expect=403)
        assert await site.json("/api/answers") == {}

    run(tmp_path, body)


def test_every_answer_carries_the_page_rules(tmp_path):
    async def body(site):
        for path, expected in (("/", 200), ("/js/app.js", 200), ("/nothing", 404),
                               ("/api/answers", 401)):
            status, _, headers = await site.get(path)
            assert status == expected
            assert headers["Cache-Control"] == "no-store", path
            policy = headers["Content-Security-Policy"]
            assert "default-src 'none'" in policy and "unsafe" not in policy
            assert "img-src 'self' https://cdn.discordapp.com;" in policy
            assert policy.count("https://") == 1 and "*" not in policy

    run(tmp_path, body)


def test_only_wizard_files_are_served(tmp_path):
    (tmp_path / "app").mkdir()
    wizard = tmp_path / "app" / "wizard"
    shutil.copytree(PACKAGE_ROOT / "wizard", wizard)
    (tmp_path / "app" / "outside.txt").write_text("outside-canary")
    (wizard / "link.txt").symlink_to(tmp_path / "app" / "outside.txt")
    (wizard / ".hidden.txt").write_text("outside-canary")
    (wizard / "dev" / "note.txt").write_text("outside-canary")

    async def body(site):
        for target in ("/../outside.txt", "/%2e%2e/outside.txt", "/%2E%2E%2Foutside.txt",
                       "/..%2foutside.txt", "/js/../../outside.txt", "/js/..%2F..%2Foutside.txt",
                       "/js%2F..%2F..%2Foutside.txt", "/..%5coutside.txt", "//etc/passwd",
                       "/%2Fetc%2Fpasswd", "/link.txt", "/.hidden.txt", "/dev/note.txt",
                       "/dev/mock-server.py", "/dev%2Fnote.txt", "/js/%00", "/README.md",
                       "/js", "/js/"):
            reply = await asyncio.to_thread(raw_get, site.server.port, target)
            status = reply.split(b" ", 2)[1]
            assert status in (b"404", b"400"), (target, status)
            assert b"outside-canary" not in reply and b"root:" not in reply, target

    run(tmp_path, body)


def test_setup_url_client_gets_a_fresh_address(tmp_path):
    async def body(site):
        old = site.address()
        client = await asyncio.create_subprocess_exec(
            "bash", str(PACKAGE_ROOT / "bin" / "vm" / "guest-setup-url.sh"),
            env={**os.environ, "XDG_RUNTIME_DIR": str(site.runtime)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = await asyncio.wait_for(client.communicate(), 30)
        new = out.decode().strip()
        assert client.returncode == 0, err.decode()
        assert new != old and new == site.address()
        _, _, headers = await site.get("/?" + urllib.parse.urlsplit(old).query)
        assert "Set-Cookie" not in headers
        await site.sign_in()
        assert await site.json("/api/answers") == {}

    run(tmp_path, body)


def test_nothing_about_a_request_is_logged(tmp_path, caplog, capfd):
    caplog.set_level(logging.DEBUG)

    async def body(site):
        token = urllib.parse.parse_qs(urllib.parse.urlsplit(site.address()).query)["t"][0]
        await site.sign_in()
        await site.get("/oauth/google/callback?state=nope&code=code-canary")
        await site.save({"github_token": "canary-github-7f3a9c"})
        logged = caplog.text + "".join(capfd.readouterr())
        for hidden in (token, "code-canary", "canary-github-7f3a9c"):
            assert hidden not in logged

    run(tmp_path, body)


# ---------------------------------------------------------------- answers

def test_partial_save_keeps_the_good_and_names_the_bad(tmp_path):
    async def body(site):
        await site.sign_in()
        errors = await site.save({
            "system_name": "  Hearth ", "discord_bot_id": "12 pasted-by-mistake",
            "cost_daily_limit": "none", "dashboard_port": "70000", "nonsense": "x",
            "owner_name": 7, "timezone": "Mars/Base"})
        assert set(errors) == {"discord_bot_id", "cost_daily_limit", "dashboard_port",
                               "nonsense", "owner_name", "timezone"}
        assert errors["discord_bot_id"] == "A Discord ID is 15 to 25 digits."
        assert "pasted-by-mistake" not in json.dumps(errors)
        assert await site.json("/api/answers") == {"system_name": "Hearth"}
        # A choice that needs more fields is saved before those fields are.
        assert await site.save({"mail_provider": "gmail", "ha_url": "http://ha.example.com"}) == {}
        # A rule that joins two fields is reported on the one being saved.
        assert set(await site.save({"cost_monthly_limit": "10"})) == {"cost_monthly_limit"}
        assert set(await site.save({"system_name": "monitor"})) == {"system_name"}
        assert await site.save({"builder_enabled": True}) == {}
        assert (await site.json("/api/answers"))["builder_enabled"] == "true"

    run(tmp_path, body)


def test_empty_clears_a_value_secrets_included(tmp_path):
    async def body(site):
        await site.sign_in()
        await site.save({"github_token": "canary-github", "cost_daily_limit": "30",
                         "owner_name": "Alex"})
        assert await site.save({"github_token": "", "cost_daily_limit": ""}) == {}
        assert await site.json("/api/answers") == {"owner_name": "Alex"}
        assert "canary-github" not in (site.config_dir / "answers.json").read_text()

    run(tmp_path, body)


def test_draft_is_private_and_a_restart_resumes(tmp_path):
    async def first(site):
        await site.sign_in()
        await site.save({"system_name": "Hearth", "github_token": "canary-github-7f3a9c"})
        draft = site.config_dir / "answers.json"
        assert stat.S_IMODE(draft.stat().st_mode) == 0o600
        assert stat.S_IMODE(site.config_dir.stat().st_mode) == 0o700
        (tmp_path / "old-cookie").write_text(site.server._cookie)

    async def second(site):
        old = f"karakos_setup={(tmp_path / 'old-cookie').read_text()}"
        reply = await asyncio.to_thread(raw_get, site.server.port, "/api/answers", None, old)
        assert reply.startswith(b"HTTP/1.1 401")
        await site.sign_in()
        assert await site.json("/api/answers") == {"system_name": "Hearth",
                                                   "github_token": {"set": True}}

    run(tmp_path, first)
    run(tmp_path, second)


def test_a_secret_is_never_returned_by_any_get(tmp_path, monkeypatch):
    fake = fake_http(lambda method, path, headers, body: (401, {"said": headers["Authorization"]}))
    monkeypatch.setattr(discord, "API", fake.url)

    async def body(site):
        await site.sign_in()
        await site.save({**REQUIRED, "mail_provider": "gmail", "calendar_mode": "google",
                         "mail_address": "alex@example.com", "ha_url": "http://ha.example.com",
                         "google_client_id": "client-example"})
        assert await site.save(CANARIES) == {}
        answers = await site.json("/api/answers")
        for key in SECRET_KEYS:
            assert answers[key] == {"set": True}, key
        seen = [json.dumps(answers)]
        gets = [p for m, p in api_routes(site.server) if m == "GET"]
        gets += ["/oauth/google/callback", "/api/schema?x=1", "/"]
        for _ in range(2):  # before an installation and after one
            for path in gets:
                if path == "/api/install/result" and len(seen) > len(gets):
                    continue  # the dashboard password is what this one is for
                status, content, headers = await site.get(path)
                seen.append(content.decode("utf-8", "replace") + str(headers))
            assert await site.json("/api/install", {}) == {"ok": True}
            assert (await site.events())[-1] == {"step": "install", "status": "done",
                                                 "text": "Karakos is installed"}
        everything = "".join(seen)
        for value in CANARIES.values():
            for line in value.split("\n"):
                assert line not in everything
        assert "canary" not in everything

    try:
        run(tmp_path, body)
    finally:
        stop(fake)


def test_a_check_that_quotes_a_secret_is_cleaned(tmp_path, monkeypatch):
    seen = {}

    def echo(answers):
        seen.update(answers)
        token = answers["github_token"]
        return connectors.CheckResult(False, f"Refused {token}.", {"sent": [token]})

    monkeypatch.setattr("connectors.github.check", echo)

    async def body(site):
        await site.sign_in()
        await site.save({"github_token": "canary-github-7f3a9c"})
        out = await site.json("/api/check/github", {})
        assert out == {"ok": False, "message": "Refused [redacted].",
                       "details": {"sent": ["[redacted]"]}}
        assert seen["mail_imap_port"] == "993"  # the connector gets the defaults too
        await site.json("/api/check/os", {}, expect=404)

    run(tmp_path, body)


# ---------------------------------------------------------------- Discord

def test_discord_routes(tmp_path, monkeypatch):
    def route(method, path, headers, body):
        if headers["Authorization"] != f"Bot {BOT_TOKEN}":
            return 401, {}
        replies = {
            "/users/@me": {"id": "100", "username": "Hearth", "avatar": "abc"},
            "/applications/@me": {"flags": 1 << 19},
            "/users/@me/guilds": [{"id": "200", "name": "Home"}],
            "/guilds/200": {"owner_id": "300"},
            "/users/300": {"username": "alex", "global_name": "Alex"},
        }
        if path == "/guilds/200/channels":
            if method == "POST":
                return 201, {"id": "403", **json.loads(body)}
            return 200, [{"id": "401", "name": "general", "type": 0, "position": 1}]
        return (200, replies[path]) if path in replies else (404, {})

    fake = fake_http(route)
    monkeypatch.setattr(discord, "API", fake.url)

    async def body(site):
        await site.sign_in()
        await site.save({"discord_bot_token": "wrong-token"})
        # A provider's refusal is a 200: 401 and 403 mean the page session only.
        refused = await site.json("/api/discord/bot", {})
        assert refused["ok"] is False and "token" in refused["message"]
        assert (await site.json("/api/discord/guilds"))["ok"] is False
        await site.save({"discord_bot_token": BOT_TOKEN})
        bot = await site.json("/api/discord/bot", {})
        assert bot["name"] == "Hearth" and bot["bot_id"] == "100"
        assert bot["message_content_intent"] is True
        assert bot["invite_url"].startswith("https://discord.com/oauth2/authorize?client_id=100&")
        assert bot["avatar_url"] == "https://cdn.discordapp.com/avatars/100/abc.png"
        assert await site.json("/api/discord/guilds") == [{"id": "200", "name": "Home"}]
        assert await site.json("/api/discord/channels?guild=200") == [
            {"id": "401", "name": "general"}]
        assert await site.json("/api/discord/channels", {"guild": "200", "name": "signals"}) == {
            "id": "403", "name": "signals"}
        assert await site.json("/api/discord/owner?guild=200") == {"id": "300", "name": "Alex"}
        assert (await site.json("/api/discord/channels?guild=../x"))["ok"] is False

    try:
        run(tmp_path, body)
    finally:
        stop(fake)


# ---------------------------------------------------------------- Google

@pytest.fixture
def fake_token_endpoint(monkeypatch):
    def route(method, path, headers, body):
        form = dict(urllib.parse.parse_qsl(body.decode()))
        route.forms.append(form)
        if form["code"] != "good-code":
            return 400, {"error": "invalid_grant"}
        return 200, {"refresh_token": "refresh-canary-7f3a9c", "access_token": "access"}

    route.forms = []
    server = fake_http(route)
    monkeypatch.setattr(google_api, "TOKEN_URL", server.url + "/token")
    yield route.forms
    stop(server)


def google_query(url: str) -> dict:
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


async def callback(site, **query):
    """As the browser comes back from Google: without the cookie."""
    async with aiohttp.ClientSession() as browser:
        url = f"{site.base}/oauth/google/callback?{urllib.parse.urlencode(query)}"
        async with browser.get(url, allow_redirects=False) as r:
            assert r.status == 302
            return r.headers["Location"]


def test_google_sign_in_and_state_reuse(tmp_path, fake_token_endpoint):
    async def body(site):
        await site.sign_in()
        assert (await site.json("/api/google/start", {}))["ok"] is False
        await site.save({"calendar_mode": "google", "google_client_id": "client-example",
                         "google_client_secret": "secret-example"})
        url = (await site.json("/api/google/start", {}))["url"]
        query = google_query(url)
        assert query["scope"] == "https://www.googleapis.com/auth/calendar.readonly"
        assert query["redirect_uri"] == f"{site.base}/oauth/google/callback"
        assert query["code_challenge_method"] == "S256" and "secret-example" not in url

        assert await callback(site, state="forged", code="good-code") == "/google.html?result=failed"
        assert await callback(site, code="good-code") == "/google.html?result=failed"
        assert not fake_token_endpoint  # nothing was exchanged for a forged state
        assert await callback(site, state=query["state"], code="good-code") \
            == "/google.html?result=ok"
        sent = fake_token_endpoint[-1]
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        assert challenge == query["code_challenge"]
        assert sent["client_secret"] == "secret-example"
        assert (await site.json("/api/answers"))["google_refresh_token"] == {"set": True}

        # The same state a second time does nothing.
        await site.save({"google_refresh_token": ""})
        assert await callback(site, state=query["state"], code="good-code") \
            == "/google.html?result=failed"
        assert len(fake_token_endpoint) == 1
        assert "google_refresh_token" not in await site.json("/api/answers")

        await site.save({"calendar_write": "true"})
        query = google_query((await site.json("/api/google/start", {}))["url"])
        assert sorted(query["scope"].split()) == [
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/calendar.readonly"]
        assert await callback(site, state=query["state"], code="bad-code") \
            == "/google.html?result=failed"

        query = google_query((await site.json("/api/google/start", {}))["url"])
        assert await callback(site, state=query["state"], error="access_denied") \
            == "/google.html?result=failed"

    run(tmp_path, body)


def test_google_state_lasts_ten_minutes(tmp_path, fake_token_endpoint):
    async def body(site):
        now = [1000.0]
        site.server.google.clock = lambda: now[0]
        await site.sign_in()
        await site.save({"calendar_mode": "google", "google_client_id": "client-example",
                         "google_client_secret": "secret-example"})
        state = google_query((await site.json("/api/google/start", {}))["url"])["state"]
        now[0] += 601
        assert await callback(site, state=state, code="good-code") == "/google.html?result=failed"
        assert not fake_token_endpoint

    run(tmp_path, body)


# ---------------------------------------------------------------- Claude

def process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


async def claude_code(site, code, expect=200):
    return await site.json("/api/claude/code", {"code": code}, expect=expect)


def test_claude_sign_in_with_a_wrong_code_first(tmp_path, monkeypatch, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    seen = tmp_path / "seen.json"
    monkeypatch.setenv("FAKE_CLAUDE_SEEN", str(seen))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "an-older-token")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an-older-key")

    async def body(site):
        await site.sign_in()
        assert (await site.json("/api/claude/status"))["state"] == "idle"
        await claude_code(site, "too-early", expect=410)
        url = (await site.json("/api/claude/start", {}))["url"]
        assert url == "https://claude.ai/oauth/authorize?request=fake"
        child = json.loads(seen.read_text())
        assert child["tty"] and child["argv"] == ["setup-token"]
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in child["env"]
        assert "ANTHROPIC_API_KEY" not in child["env"]
        assert child["env"]["BROWSER"].endswith("true")  # no second tab

        wrong = await claude_code(site, "wrong#code")
        assert wrong["ok"] is False and "code" in wrong["message"]
        status = await site.json("/api/claude/status")
        assert status["state"] == "waiting" and status["signed_in"] is False
        assert await claude_code(site, "good#code") == {"ok": True}
        assert await site.json("/api/claude/status") == {
            "state": "done", "message": "", "signed_in": True}
        assert process_gone(child["pid"])
        assert (await site.json("/api/answers"))["claude_oauth_token"] == {"set": True}

        draft = site.config_dir / "answers.json"
        assert json.loads(draft.read_text())["claude_oauth_token"] == FAKE_TOKEN
        # ...and nowhere else.
        holders = [p for folder in (site.tmp, site.runtime) for p in folder.rglob("*")
                   if p.is_file() and not p.is_symlink() and FAKE_TOKEN in p.read_text("utf-8", "replace")]
        assert holders == [draft]
        out = capfd.readouterr()
        assert FAKE_TOKEN not in caplog.text + out.out + out.err

    run(tmp_path, body)


def test_claude_retry_with_another_address_starts_over(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_NEW_URL", "1")

    async def body(site):
        await site.sign_in()
        await site.json("/api/claude/start", {})
        out = await claude_code(site, "wrong", expect=410)
        assert "Sign in again" in out["message"]
        assert (await site.json("/api/claude/status"))["state"] == "failed"

    run(tmp_path, body)


def test_claude_attempt_lasts_five_minutes(tmp_path, monkeypatch):
    assert claude_signin.LIFETIME == 300
    assert setup_app.Config(Path(), Path(), Path()).claude_lifetime == 300
    seen = tmp_path / "seen.json"
    monkeypatch.setenv("FAKE_CLAUDE_SEEN", str(seen))

    async def body(site):
        await site.sign_in()
        await site.json("/api/claude/start", {})
        await asyncio.sleep(2.5)  # past the shortened lifetime
        status = await site.json("/api/claude/status")
        assert status["state"] == "failed" and "too long" in status["message"]
        assert process_gone(json.loads(seen.read_text())["pid"])
        late = await claude_code(site, "good#code", expect=410)
        assert late["ok"] is False and "too long" in late["message"]
        assert "claude_oauth_token" not in await site.json("/api/answers")
        # A new attempt works.
        await site.json("/api/claude/start", {})
        assert await claude_code(site, "good#code") == {"ok": True}

    run(tmp_path, body, claude_lifetime=2)


def test_claude_command_that_gives_up_on_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_EXPIRE", "1")

    async def body(site):
        await site.sign_in()
        await site.json("/api/claude/start", {})
        await asyncio.sleep(1.5)
        out = await claude_code(site, "good#code", expect=410)
        assert out["ok"] is False
        assert "claude_oauth_token" not in await site.json("/api/answers")

    run(tmp_path, body)


def test_claude_start_replaces_a_running_attempt(tmp_path, monkeypatch):
    seen = tmp_path / "seen.json"
    monkeypatch.setenv("FAKE_CLAUDE_SEEN", str(seen))

    async def body(site):
        await site.sign_in()
        await site.json("/api/claude/start", {})
        first = json.loads(seen.read_text())["pid"]
        await site.json("/api/claude/start", {})
        assert process_gone(first)
        assert await claude_code(site, "good#code") == {"ok": True}

    run(tmp_path, body)


def test_claude_missing_or_silent(tmp_path):
    async def missing(site):
        await site.sign_in()
        out = await site.json("/api/claude/start", {})
        assert out["ok"] is False and "not installed" in out["message"]

    async def silent(site):
        await site.sign_in()
        out = await site.json("/api/claude/start", {})
        assert out["ok"] is False and "did not start" in out["message"]

    run(tmp_path, missing, claude_command=[str(tmp_path / "no-claude")])
    run(tmp_path, silent, claude_command=["sleep", "30"], claude_step_timeout=1)


def test_screen_keeps_characters_a_redraw_jumps_over():
    screen = claude_signin.Screen()
    screen.feed("abcdefgh\r\n\x1b[1Axx\x1b[5Gyy\r\n")
    assert screen.text() == "xxcdyygh\n"
    screen.feed("one\x1b[9Gtwo\x1b[")  # an escape split between two reads
    screen.feed("2K\rthree")
    assert screen.text().splitlines()[-1] == "three"


# ---------------------------------------------------------------- install

async def ready(site, **extra):
    await site.sign_in()
    assert await site.save({**REQUIRED, **extra}) == {}
    return site


def test_install_needs_claude_and_complete_answers(tmp_path):
    async def body(site):
        await site.sign_in()
        out = await site.json("/api/install", {})
        assert out["ok"] is False and "claude_oauth_token" in out["errors"]
        await site.save({"claude_oauth_token": "claude-token-example", "mail_provider": "gmail"})
        out = await site.json("/api/install", {})
        assert out["ok"] is False
        assert out["errors"]["system_name"] == "Fill this in."
        assert out["errors"]["mail_password"] == "Fill this in."
        assert not (site.fake_dir / "argv").exists()
        assert not (site.config_dir / "install-answers.json").exists()
        await site.json("/api/install/result", expect=409)

    run(tmp_path, body)


def test_install_runs_setup_and_shows_the_password_once(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_app, "host_timezone", lambda: "America/New_York")

    async def body(site):
        await ready(site)
        hold = site.fake_dir / "hold"
        hold.write_text("")
        assert await site.json("/api/install", {}) == {"ok": True}
        assert await site.json("/api/install", {}) == {"ok": True}  # no second run
        first = asyncio.create_task(site.events())
        await site.json("/api/install/result", expect=409)
        hold.unlink()
        events = await first

        answers_file = site.config_dir / "install-answers.json"
        assert (site.fake_dir / "argv").read_text().split("\n")[:3] == [
            "--native", "--answers", str(answers_file)]
        assert (site.fake_dir / "answers-mode").read_text().strip() == "600"
        given = json.loads((site.fake_dir / "answers-seen.json").read_text())
        assert given["timezone"] == "America/New_York"  # empty means this computer's
        assert not answers_file.exists()

        steps = ["check", "config", "python", "dashboard", "services", "health"]
        assert [(e["step"], e["status"]) for e in events] == [
            pair for s in steps for pair in ((s, "running"), (s, "done"))] + [("install", "done")]
        assert all(set(e) == {"step", "status", "text"} and e["text"] for e in events)
        assert await site.events() == events  # a new connection hears it all again

        result = await site.json("/api/install/result")
        assert result == {"dashboard_url": "http://127.0.0.1:3111",
                          "dashboard_password": "dash-pass-example+/==",
                          "extra_agent_failures": []}
        await site.json("/api/install/result", expect=410)
        assert "dash-pass" not in json.dumps(await site.events())

    run(tmp_path, body)


def test_a_failing_install_is_reported_without_secrets(tmp_path, monkeypatch):
    # Keep every line, so that each secret the script prints is looked for.
    monkeypatch.setattr(install, "TAIL_LINES", 1000)
    secrets_given = {**CANARIES, "claude_oauth_token": "claude-canary-7f3a9c",
                     "notify_url": "https://ntfy.example.com/canary topic's-7f3a9c"}

    async def body(site):
        await ready(site, mail_provider="gmail", mail_address="alex@example.com",
                    calendar_mode="link", ha_url="http://ha.example.com")
        assert await site.save(secrets_given) == {}
        (site.fake_dir / "fail").write_text("")
        assert await site.json("/api/install", {}) == {"ok": True}
        events = await site.events()
        text = json.dumps(events)
        assert events[-1] == {"step": "install", "status": "failed",
                              "text": "The installation stopped"}
        assert events[-2] == {"step": "dashboard", "status": "failed",
                              "text": "The dashboard could not be built."}
        assert [e["step"] for e in events if e["status"] == "done"] == ["check", "config", "python"]
        # The last lines of the program are there to copy...
        assert "npm ERR! last words" in text and "npm ERR! owner_name was Alex" in text
        for key in ("claude_oauth_token", "discord_bot_token", "mail_password", "ha_token",
                    "calendar_links", "notify_url", "github_token"):
            assert f"npm ERR! {key} was [redacted]" in text, key
        # ...with nothing secret in them.
        for hidden in ("canary", "dash-pass-example", "krkos_generated_0123456789",
                       "abcdefghijklmnopqrstuvwxyz", "\\u001b"):
            assert hidden not in text, hidden
        assert await site.events() == events
        await site.json("/api/install/result", expect=409)
        assert not (site.config_dir / "install-answers.json").exists()
        assert not (site.app_dir / ".setup-state.json").exists()
        # Left behind, it would keep the setup service from starting again.
        assert not (site.app_dir / "config" / ".env").exists()
        # Kept, it would pin the agents' first names for the next try.
        assert not (site.app_dir / "config" / "agents.yaml").exists()
        assert (site.config_dir / "answers.json").exists()  # to try again with

        (site.fake_dir / "fail").unlink()
        assert await site.json("/api/install", {}) == {"ok": True}
        assert (await site.events())[-1]["status"] == "done"

    run(tmp_path, body)


def test_installed_but_silent_is_a_failure_that_can_be_asked_again(tmp_path):
    answers = []

    async def sick_once(env):
        assert env["AGENT_SERVER_TOKEN"] == "krkos_generated_0123456789"
        answers.append(len(answers) > 0)
        return answers[-1]

    async def body(site):
        await ready(site)
        await site.json("/api/install", {})
        events = await site.events()
        assert (events[-2]["step"], events[-2]["status"]) == ("health", "failed")
        await site.json("/api/install/result", expect=409)
        assert (site.app_dir / "config" / ".env").exists()  # it is installed
        (site.fake_dir / "argv").unlink()
        await site.json("/api/install", {})
        assert (await site.events())[-1]["status"] == "done"
        assert not (site.fake_dir / "argv").exists()  # setup.sh did not run twice

    run(tmp_path, body, health=sick_once)


def test_changed_answers_run_setup_again_and_keep_an_older_env(tmp_path):
    async def sick(env):
        return False

    async def body(site):
        (site.app_dir / "config").mkdir()
        (site.app_dir / "config" / ".env").write_text("OLD=1\n")
        await ready(site)
        (site.fake_dir / "fail").write_text("")
        await site.json("/api/install", {})
        await site.events()
        assert (site.app_dir / "config" / ".env").exists()  # it was there before
        (site.fake_dir / "fail").unlink()
        await site.json("/api/install", {})
        await site.events()
        (site.fake_dir / "argv").unlink()
        await site.save({"owner_name": "Sam"})
        await site.json("/api/install", {})
        await site.events()
        assert (site.fake_dir / "argv").exists()

    run(tmp_path, body, health=sick)


def test_something_left_running_does_not_hang_the_stream(tmp_path):
    async def body(site):
        setup = site.app_dir / "setup.sh"
        setup.write_text("#!/bin/sh\nsleep 60 &\necho '==> Prerequisites OK'\nexit 0\n")
        await ready(site)
        await site.json("/api/install", {})
        events = await asyncio.wait_for(site.events(), 15)
        assert events[-1]["status"] == "done"

    run(tmp_path, body)


def test_events_without_an_installation(tmp_path):
    async def body(site):
        await site.sign_in()
        events = await site.events()
        assert [(e["step"], e["status"]) for e in events] == [("install", "failed")]

    run(tmp_path, body)


def test_server_stops_after_a_finished_install_and_deletes_the_draft(tmp_path):
    assert setup_app.Config(Path(), Path(), Path()).stop_after == 600

    async def body(site):
        await ready(site)
        await site.json("/api/install", {})
        await site.events()
        assert (site.config_dir / "answers.json").exists()
        await asyncio.wait_for(site.server.stopped.wait(), 10)
        assert not site.config_dir.exists()
        assert not site.server.url_file.exists() and not site.server.socket_path.exists()
        with pytest.raises(aiohttp.ClientError):
            await site.get("/")

    run(tmp_path, body, stop_after=0.5)


def test_a_stop_before_the_end_keeps_the_draft(tmp_path):
    async def body(site):
        await ready(site)
        (site.fake_dir / "hold").write_text("")
        await site.json("/api/install", {})
        while not (site.fake_dir / "argv").exists():
            await asyncio.sleep(0.05)
        await site.server.stop()
        assert (site.config_dir / "answers.json").exists()
        assert not (site.config_dir / "install-answers.json").exists()

    run(tmp_path, body)


def test_the_step_markers_are_what_the_scripts_print():
    printed = (PACKAGE_ROOT / "setup.sh").read_text() \
        + (PACKAGE_ROOT / "bin" / "native-install.sh").read_text()
    for marker, step in install.MARKERS:
        words = marker.removeprefix("==> ")
        assert f'log "{words}' in printed or f'say "{words}' in printed, marker
        assert step in [s[0] for s in install.STEPS]


def test_health_asks_the_agent_server_and_the_dashboard():
    asked = []

    def route(method, path, headers, body):
        asked.append((path, headers.get("Authorization")))
        return 200, {}

    server = fake_http(route)
    port = server.url.rsplit(":", 1)[1]
    env = {"AGENT_SERVER_PORT": port, "DASHBOARD_PORT": port, "AGENT_SERVER_TOKEN": "tok"}
    try:
        assert asyncio.run(install.wait_for_health(env, timeout=5)) is True
    finally:
        stop(server)
    assert asked == [("/health", "Bearer tok"), ("/login", None)]
    assert asyncio.run(install.wait_for_health(env, timeout=0)) is False


def test_the_draft_is_the_file_the_terminal_wizard_uses(tmp_path, monkeypatch):
    module = import_script("setup-server")
    cli = import_script("setup-cli")
    monkeypatch.setenv("HOME", str(tmp_path))
    for base in (None, str(tmp_path / "xdg")):
        if base:
            monkeypatch.setenv("XDG_CONFIG_HOME", base)
        else:
            monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        assert module.config_from_environment().config_dir / "answers.json" == cli.progress_path()


def test_entry_point_refuses_a_missing_runtime_folder(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path / "gone")}
    done = subprocess.run([sys.executable, str(PACKAGE_ROOT / "bin" / "setup-server.py")],
                          env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and "does not exist" in done.stderr
