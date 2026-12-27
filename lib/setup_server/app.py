"""The routes, the page session, the start address and the server's lifetime.

Only 127.0.0.1 is ever listened on. Nothing about a request is logged: the
first address holds the start token and the Google callback holds a code.
"""
from __future__ import annotations

import asyncio
import hmac
import importlib
import json
import logging
import os
import secrets
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import available_timezones

from aiohttp import web

import connectors
from connectors import discord
import settings_schema as schema
import setup_answers as sa

from . import install
from .claude import LIFETIME, STEP_TIMEOUT, ClaudeSignIn, SignInError
from .google import GoogleSignIn
from .store import Store, install_errors, write_private

log = logging.getLogger("karakos-setup")

PORT = 8790
STOP_AFTER = 600
COOKIE = "karakos_setup"
CHECKS = ("discord", "mail", "calendar", "home_assistant", "notify", "github")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
       "connect-src 'self'; img-src 'self' https://cdn.discordapp.com; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


@dataclass
class Config:
    app_dir: Path
    config_dir: Path
    runtime_dir: Path
    port: int = PORT
    claude_command: list = field(default_factory=lambda: ["claude", "setup-token"])
    setup_command: list | None = None
    claude_lifetime: float = LIFETIME
    claude_step_timeout: float = STEP_TIMEOUT
    stop_after: float = STOP_AFTER
    health: object = install.wait_for_health

    @property
    def wizard_dir(self) -> Path:
        return Path(self.app_dir) / "wizard"


def host_timezone() -> str:
    """This machine's IANA time zone name, or ""."""
    names = []
    try:
        names.append(Path("/etc/timezone").read_text().strip())
    except OSError:
        pass
    target = os.path.realpath("/etc/localtime")
    names.append(target.partition("zoneinfo/")[2])
    known = available_timezones()
    return next((n for n in names if n in known), "")


def port_is_taken(port: int) -> bool:
    """Return True when TCP port on 127.0.0.1 is already in use."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def _ok(data=None):
    return web.json_response({"ok": True} if data is None else data)


def _refuse(message: str, status: int = 200, **extra):
    return web.json_response({"ok": False, "message": message, **extra}, status=status)


def _same(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


def _without_secrets(value, secret_values):
    if isinstance(value, str):
        for secret in secret_values:
            if len(secret) >= 6:
                value = value.replace(secret, install.MASK)
        return value
    if isinstance(value, dict):
        return {k: _without_secrets(v, secret_values) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_without_secrets(v, secret_values) for v in value]
    return value


class SetupServer:
    def __init__(self, config: Config):
        self.config = config
        self.port = config.port
        self.store = Store(config.config_dir)
        self.claude = ClaudeSignIn(
            config.claude_command, self._save_claude_token,
            lifetime=config.claude_lifetime, step_timeout=config.claude_step_timeout)
        self.google = GoogleSignIn()
        self.run: install.Run | None = None
        self.url_file = Path(config.runtime_dir) / "karakos-setup.url"
        self.socket_path = Path(config.runtime_dir) / "karakos-setup.sock"
        self.stopping = False
        self.stopped = asyncio.Event()
        self._token = ""
        self._cookie = secrets.token_urlsafe(32)
        self._runner = None
        self._control = None
        self._stop_timer = None
        self._stop_task = None

    # ------------------------------------------------------------ lifetime

    def new_address(self) -> str:
        """A start address. It works once, and replaces any unused one."""
        self._token = secrets.token_urlsafe(32)
        url = f"http://127.0.0.1:{self.port}/?t={self._token}"
        write_private(self.url_file, url + "\n")
        return url

    async def start(self) -> None:
        self._runner = web.AppRunner(self.build_app(), access_log=None, shutdown_timeout=2)
        await self._runner.setup()
        # The port first: if another setup server has it, its files stay as they are.
        try:
            await web.TCPSite(self._runner, "127.0.0.1", self.config.port).start()
        except OSError:
            await self._runner.cleanup()
            self._runner = None
            raise
        self.port = self._runner.addresses[0][1]
        self.socket_path.unlink(missing_ok=True)
        self._control = await asyncio.start_unix_server(self._on_control, str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        self.new_address()

    def request_stop(self) -> None:
        if not self._stop_task:
            self._stop_task = asyncio.get_running_loop().create_task(self.stop())

    async def stop(self) -> None:
        if self.stopping:
            return
        self.stopping = True
        if self._stop_timer:
            self._stop_timer.cancel()
        self.claude.close()
        if self.run:
            if self.run.status == "running":
                self.run.kill()
                self.run.task.cancel()
                await asyncio.gather(self.run.task, return_exceptions=True)
            elif self.run.status == "done":
                self.store.delete()
            self.run.changed.set()
        if self._control:
            self._control.close()
            self.socket_path.unlink(missing_ok=True)
            self.url_file.unlink(missing_ok=True)
        if self._runner:
            await self._runner.cleanup()
        self.stopped.set()

    async def _on_control(self, reader, writer) -> None:
        try:
            if (await asyncio.wait_for(reader.readline(), 5)).strip() == b"url":
                writer.write((self.new_address() + "\n").encode())
                await writer.drain()
        except (OSError, ValueError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()

    def _save_claude_token(self, token: str) -> dict:
        return self.store.update({"claude_oauth_token": token})

    def _install_ended(self, ok: bool) -> None:
        if ok and not self.stopping:
            self._stop_timer = asyncio.get_running_loop().call_later(
                self.config.stop_after, self.request_stop)

    # ------------------------------------------------------------ the app

    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._guard], client_max_size=256 * 1024)

        async def headers(request, response):
            response.headers.update(HEADERS)

        app.on_response_prepare.append(headers)
        r = app.router

        def get(path, handler):
            r.add_get(path, handler, allow_head=False)

        get("/api/schema", self.get_schema)
        get("/api/answers", self.get_answers)
        r.add_post("/api/answers", self.post_answers)
        r.add_post("/api/check/{name}", self.post_check)
        r.add_post("/api/discord/bot", self.post_bot)
        get("/api/discord/guilds", self.get_guilds)
        get("/api/discord/channels", self.get_channels)
        r.add_post("/api/discord/channels", self.post_channel)
        get("/api/discord/owner", self.get_owner)
        r.add_post("/api/claude/start", self.post_claude_start)
        r.add_post("/api/claude/code", self.post_claude_code)
        get("/api/claude/status", self.get_claude_status)
        r.add_post("/api/google/start", self.post_google_start)
        get("/oauth/google/callback", self.get_google_callback)
        r.add_post("/api/install", self.post_install)
        get("/api/install/events", self.get_events)
        get("/api/install/result", self.get_result)
        get("/api/greeting", self.get_greeting)
        get("/api/ports", self.get_ports)
        get("/{path:.*}", self.get_file)
        return app

    @web.middleware
    async def _guard(self, request, handler):
        # Another name for this address is how a web page elsewhere would reach it.
        if request.headers.get("Host") not in (f"127.0.0.1:{self.port}",
                                               f"localhost:{self.port}"):
            return web.json_response({"error": "wrong host"}, status=403)
        resource = request.match_info.route.resource
        matched = resource.canonical if resource else ""
        if matched.startswith("/api/") or request.path == "/api" \
                or request.path.startswith("/api/"):
            if not _same(request.cookies.get(COOKIE, ""), self._cookie):
                return web.json_response({"error": "not signed in"}, status=401)
            if request.method == "POST" and request.headers.get("X-Karakos-Setup") != "1":
                return web.json_response({"error": "missing setup header"}, status=403)
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except Exception as exc:  # no text, no traceback: either could hold a secret
            log.error("request to %s failed (%s)", request.path, type(exc).__name__)
            return _refuse("Something went wrong in setup.", status=500)

    async def _body(self, request) -> dict:
        try:
            body = json.loads(await request.read() or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text="The request must be a JSON object.")
        return body

    # ------------------------------------------------------------ pages

    async def get_file(self, request):
        name = request.match_info["path"]
        if not name and "t" in request.query:
            response = web.Response(status=302, headers={"Location": "/"})
            if _same(request.query["t"], self._token):
                self._token = ""
                response.set_cookie(COOKIE, self._cookie, httponly=True, samesite="Strict",
                                    path="/")
            return response
        name = name or "index.html"
        parts = name.split("/")
        if any(not p or p.startswith(".") or "\\" in p or "\0" in p for p in parts):
            raise web.HTTPNotFound()
        root = self.config.wizard_dir.resolve()
        path = (root / name).resolve()
        if root not in path.parents or path.relative_to(root).parts[0] == "dev" \
                or path.suffix not in TYPES or not path.is_file():
            raise web.HTTPNotFound()
        return web.Response(body=path.read_bytes(),
                            headers={"Content-Type": TYPES[path.suffix]})

    # ------------------------------------------------------------ answers

    async def get_schema(self, request):
        return _ok(schema.as_json())

    async def get_answers(self, request):
        return _ok(self.store.public())

    async def post_answers(self, request):
        return _ok({"errors": self.store.update(await self._body(request))})

    def _settings(self) -> dict:
        """Saved answers with defaults, as the connectors read them."""
        settings = self.store.filled()
        if not settings.get("timezone"):
            settings["timezone"] = host_timezone()
        return settings

    async def post_check(self, request):
        name = request.match_info["name"]
        if name not in CHECKS:
            return _refuse("There is no test of that name.", status=404)
        module = importlib.import_module(f"connectors.{name}")
        result = await asyncio.to_thread(module.check, self._settings())
        return web.json_response(_without_secrets(
            {"ok": result.ok, "message": result.message, "details": result.details},
            self.store.secrets()))

    # ------------------------------------------------------------ Discord

    async def _discord(self, call, *args):
        try:
            found = await asyncio.to_thread(call, self.store.values.get("discord_bot_token"),
                                            *args)
        except connectors.ConnectorError as exc:
            return _refuse(str(exc))
        except Exception as exc:
            log.error("Discord call failed (%s)", type(exc).__name__)
            return _refuse("Discord sent an answer that could not be read. Try again.")
        return web.json_response(found)

    async def post_bot(self, request):
        def bot(token):
            me = discord.bot(token)
            return {**me, "invite_url": discord.invite_url(me["bot_id"])}

        return await self._discord(bot)

    async def get_guilds(self, request):
        return await self._discord(discord.guilds)

    async def get_channels(self, request):
        return await self._discord(discord.channels, request.query.get("guild", ""))

    async def post_channel(self, request):
        body = await self._body(request)
        return await self._discord(discord.create_channel, body.get("guild"), body.get("name"))

    async def get_owner(self, request):
        return await self._discord(discord.guild_owner, request.query.get("guild", ""))

    # ------------------------------------------------------------ sign-ins

    async def post_claude_start(self, request):
        try:
            return _ok({"url": await self.claude.start()})
        except SignInError as exc:
            return _refuse(str(exc), exc.status)

    async def post_claude_code(self, request):
        body = await self._body(request)
        try:
            await self.claude.submit(body.get("code"))
        except SignInError as exc:
            return _refuse(str(exc), exc.status)
        return _ok()

    async def get_claude_status(self, request):
        return _ok({**self.claude.status(),
                    "signed_in": bool(self.store.values.get("claude_oauth_token"))})

    async def post_google_start(self, request):
        values = self.store.filled()
        client_id = values.get("google_client_id")
        client_secret = values.get("google_client_secret")
        if not client_id or not client_secret:
            return _refuse("Fill in the client ID and client secret first.")
        url = self.google.start(client_id, client_secret,
                                values.get("calendar_write") == "true",
                                f"http://127.0.0.1:{self.port}/oauth/google/callback")
        return _ok({"url": url})

    async def get_google_callback(self, request):
        # No cookie here: the browser holds back a Strict cookie when Google
        # sends it back. The one-time state value is what is checked.
        pending = self.google.take(request.query.get("state", ""))
        code = request.query.get("code", "")
        done = False
        if pending and code and "error" not in request.query:
            token = await asyncio.to_thread(self.google.exchange, pending, code)
            done = bool(token) and not self.store.update({"google_refresh_token": token})
        raise web.HTTPFound(f"/google.html?result={'ok' if done else 'failed'}")

    # ------------------------------------------------------------ install

    async def post_install(self, request):
        if self.run and self.run.status in ("running", "done"):
            return _ok()
        if not self.store.values.get("claude_oauth_token"):
            return _refuse("Sign in to Claude before you install.",
                           errors={"claude_oauth_token": "Sign in to Claude to continue."})
        answers = dict(self.store.values)
        if not answers.get("timezone") and host_timezone():
            answers["timezone"] = host_timezone()
        answers_file = self.store.directory / "install-answers.json"
        text = json.dumps(answers)
        write_private(answers_file, text)
        _, problems = sa.load(answers_file, env={})
        if problems:
            answers_file.unlink(missing_ok=True)
            return _refuse("Some answers need a look before installing.",
                           errors=install_errors(problems))
        command = self.config.setup_command or [
            str(Path(self.config.app_dir) / "setup.sh"), "--native"]
        # setup.sh refuses to run beside the services it installed. When only
        # the health check failed and nothing changed, ask them again.
        again = self.run is not None and self.run.installed and self.run.answers == text
        self.run = install.Run(command, answers_file, self.config.app_dir, self.store.secrets(),
                               health=self.config.health, on_end=self._install_ended,
                               setup=not again)
        return _ok()

    async def get_events(self, request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)

        async def send(event):
            await response.write(f"data: {json.dumps(event)}\n\n".encode())

        run = self.run
        try:
            if run is None:
                await send({"step": "install", "status": "failed",
                            "text": "The installation is not running. Start it again."})
                return response
            sent = 0
            while not self.stopping:
                changed = run.changed
                while sent < len(run.events):
                    await send(run.events[sent])
                    sent += 1
                if run.status != "running" and sent == len(run.events):
                    break
                try:
                    await asyncio.wait_for(changed.wait(), 10)
                except asyncio.TimeoutError:
                    await response.write(b": still here\n\n")
        except (ConnectionError, OSError):
            pass
        return response

    async def get_greeting(self, request):
        greeting_file = Path(self.config.app_dir) / "data" / "first-greeting.json"
        if not greeting_file.exists():
            return _ok({"ok": True, "greeting": ""})
        try:
            data = json.loads(greeting_file.read_text(encoding="utf-8"))
            text = str(data.get("text", "")).strip() if isinstance(data, dict) else ""
        except (OSError, ValueError):
            text = ""
        return _ok({"ok": True, "greeting": text})

    async def get_ports(self, request):
        raw = self.store.values.get("dashboard_port") or "3000"
        try:
            port = int(raw)
        except ValueError:
            port = 3000
        return _ok({"ok": True, "dashboard_port": port, "taken": port_is_taken(port)})

    async def get_result(self, request):
        run = self.run
        if run is None or run.status != "done":
            return _refuse("The installation has not finished.", status=409)
        if run.shown:
            return _refuse("The password was shown once already.", status=410)
        run.shown = True
        return web.json_response(run.result())
