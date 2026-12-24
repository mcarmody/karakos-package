#!/usr/bin/env python3
"""The real setup server with stand-ins for everything outside this computer,
so that walk.py can try the pages against it.

    python3 wizard/dev/real-server.py [--port 8791] [--fast] [--fail] [--filled]

The server, its page session, its checks of each value, the Claude terminal and
the installation stream are the product's own. Discord, the connection tests,
Google, `claude` (tests/fake_setup_token.py) and setup.sh are stand-ins. It
keeps its files in a temporary folder and runs nothing on this computer.
Values that make it refuse are the mock server's: any secret containing "bad",
a bot token containing "nointent", the Claude code "wrong".
"""
import argparse
import asyncio
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

from connectors import CheckResult, ConnectorError, discord  # noqa: E402
from connectors import calendar, github, home_assistant, mail, notify  # noqa: E402
from connectors import google as google_api  # noqa: E402
from setup_server import google  # noqa: E402
from setup_server.app import Config, SetupServer  # noqa: E402

FILLED = {
    "system_name": "Hearth", "owner_name": "Alex", "timezone": "America/New_York",
    "location": "Portland, Oregon", "claude_oauth_token": "example",
    "discord_bot_token": "example", "discord_bot_id": "1000000000000001",
    "discord_server_id": "1000000000000002", "channel_general": "1000000000000003",
    "channel_signals": "1000000000000004", "owner_discord_id": "1000000000000005",
}
SETUP = r"""#!/usr/bin/env bash
step() { sleep "$FAKE_GAP"; echo "==> $1"; }
step 'Prerequisites OK'
mkdir -p config
printf 'DASHBOARD_PASSWORD=example-password-0000\nDASHBOARD_PORT=3000\n' > config/.env
step 'Python environment (.venv)'
step 'Dashboard build'
sleep "$FAKE_GAP"
if [ "$FAKE_FAIL" = 1 ]; then echo 'npm ERR! The dashboard could not be downloaded.'; exit 1; fi
step 'systemd user units'
"""
state = {"joined": False, "channels": []}


def bot(token):
    if not token or "bad" in token:
        raise ConnectorError("Discord refused this token. Copy it again, or reset it and copy "
                             "the new one.")
    return {"bot_id": "1000000000000001", "name": "Hearth", "avatar_url": "",
            "message_content_intent": "nointent" not in token}


def create_channel(token, guild, name):
    made = {"id": str(1000000000000100 + len(state["channels"])), "name": name}
    state["channels"].append(made)
    return made


def checker(secret_key, refusal, success):
    def check(answers):
        if "bad" in answers.get(secret_key, ""):
            return CheckResult(False, refusal)
        return CheckResult(True, success)
    return check


def stand_ins(base):
    discord.bot = bot
    discord.invite_url = lambda bot_id: f"{base}/dev/page?for=Discord"
    discord.guilds = lambda token: (
        [{"id": "1000000000000002", "name": "Home"}] if state["joined"] else [])
    discord.channels = lambda token, guild: list(state["channels"])
    discord.create_channel = create_channel
    discord.guild_owner = lambda token, guild: {"id": "1000000000000005", "name": "Alex"}
    refused = "The address did not accept this token."
    discord.check = checker("discord_bot_token", refused,
                            "Connected. The bot can read and write in both channels.")
    mail.check = checker("mail_password", "Google refused the password. Use an app password, "
                         "not your normal one.", "Connected. 214 messages in the inbox.")
    calendar.check = checker("caldav_password", refused, "Connected. 3 calendars found.")
    home_assistant.check = checker("ha_token", refused, "Connected. 48 devices found.")
    notify.check = checker("notify_url", refused, "A test message was sent. Look at your phone.")
    github.check = checker("github_token", refused, "Connected. 2 repositories can be read.")
    google_api.AUTH_URL = f"{base}/dev/google"
    google.GoogleSignIn.exchange = staticmethod(lambda pending, code: "example")


class DevServer(SetupServer):
    """The product's server plus the few /dev/ addresses walk.py uses."""

    filled = False

    def reset(self):
        self.claude.close()
        self.run = None
        self.store.values = dict(FILLED) if self.filled else {}
        self.store._save()
        state["joined"] = self.filled
        state["channels"] = [{"id": "1000000000000003", "name": "general"},
                             {"id": "1000000000000006", "name": "photos"}]
        if self.filled:
            state["channels"].append({"id": "1000000000000004", "name": "signals"})

    async def get_file(self, request):
        name, query = request.match_info["path"], request.query
        if name == "dev/reset":
            self.reset()
            return web.Response(status=302, headers={"Location": self.new_address()})
        if name == "dev/join":
            state["joined"] = True
            return web.json_response({"ok": True})
        if name == "dev/page":
            return web.Response(content_type="text/html", text=(
                f"<title>Stand-in</title><p>This stands in for {query['for']}.</p>"
                if query.get("for") in ("Claude", "Discord") else "<title>Stand-in</title>"))
        if name == "dev/google":
            back = f"/oauth/google/callback?state={quote(query.get('state', ''))}&amp;code=example"
            return web.Response(content_type="text/html", text=(
                f'<title>Stand-in for Google</title><a id="go" href="{back}">Allow</a>'))
        return await super().get_file(request)


async def serve(options, folder: Path):
    app_dir = folder / "app"
    app_dir.mkdir()
    (app_dir / "wizard").symlink_to(ROOT / "wizard")
    setup = app_dir / "setup.sh"
    setup.write_text(SETUP)
    setup.chmod(0o755)
    (folder / "run").mkdir()
    (folder / "config").mkdir()
    os.environ["FAKE_GAP"] = "0.35" if options.fast else "3"
    os.environ["FAKE_FAIL"] = "1" if options.fail else "0"
    base = f"http://127.0.0.1:{options.port}"
    os.environ["FAKE_CLAUDE_URL"] = f"{base}/dev/page?for=Claude"
    stand_ins(base)

    async def healthy(env):
        await asyncio.sleep(float(os.environ["FAKE_GAP"]))
        return True

    server = DevServer(Config(
        app_dir=app_dir, config_dir=folder / "config" / "karakos-setup",
        runtime_dir=folder / "run", port=options.port, health=healthy,
        claude_command=[sys.executable, str(ROOT / "tests" / "fake_setup_token.py")]))
    server.filled = options.filled
    server.reset()
    await server.start()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, server.request_stop)
    print(f"{base}/dev/reset", flush=True)
    await server.stopped.wait()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--fast", action="store_true", help="short install steps")
    ap.add_argument("--fail", action="store_true", help="the install fails")
    ap.add_argument("--filled", action="store_true", help="start with the needed answers")
    options = ap.parse_args()
    os.umask(0o077)
    folder = Path(tempfile.mkdtemp(prefix="ks-walk-"))
    try:
        asyncio.run(serve(options, folder))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
