#!/usr/bin/env python3
"""Pictures of the /chat page: the built dashboard against the real agent server
with an invented workspace. Nothing talks to Discord or to a model.

    cd dashboard && npm ci && npm run build && cd ..
    python3 tests/chat_screenshots.py [out-dir]

Needs Playwright with Chromium (pip install playwright; playwright install chromium).
The default out-dir is docs/screenshots/chat.
"""
import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

TOKEN, SECRET = "screenshot-token", "screenshot-session-secret"
GENERAL, PLANTS, SIGNALS = "555000000000000001", "555000000000000002", "555000000000000003"
NOW = datetime.now(timezone.utc).replace(hour=17, minute=54, second=0, microsecond=0)

AGENTS = """\
version: 2
agents:
  main:
    name: Robin
    role: primary
  plants:
    name: Wren
    role: custom
    shards:
      - id: plants
        channels: [plants]
  relay:
    name: Finch
    role: monitor
"""
CHANNELS = {"server_id": "42", "channels": {
    "general": {"id": GENERAL, "default_agent": "main"},
    "plants": {"id": PLANTS, "default_agent": "plants", "description": "Wren, the plant agent"},
    "signals": {"id": SIGNALS, "default_agent": "main", "description": "Alerts and health checks"},
}}

PLANT = """<svg xmlns="http://www.w3.org/2000/svg" width="300" height="168" viewBox="0 0 300 168">
<rect width="300" height="168" fill="#cfdcc0"/><rect y="128" width="300" height="40" fill="#8a6a4c"/>
<path d="M150 132C146 96 156 60 150 24" stroke="#4e7033" stroke-width="6" fill="none"/>
<g fill="#5d8a3a"><ellipse cx="118" cy="50" rx="32" ry="12" transform="rotate(-30 118 50)"/>
<ellipse cx="186" cy="44" rx="32" ry="12" transform="rotate(28 186 44)"/>
<ellipse cx="112" cy="84" rx="32" ry="12" transform="rotate(-16 112 84)"/>
<ellipse cx="190" cy="82" rx="32" ry="12" transform="rotate(18 190 82)"/></g>
<g fill="#dcc04c"><ellipse cx="108" cy="114" rx="32" ry="12" transform="rotate(-8 108 114)"/>
<ellipse cx="196" cy="114" rx="32" ry="12" transform="rotate(10 196 114)"/></g>
<circle cx="134" cy="70" r="10" fill="#c8432b"/><circle cx="168" cy="62" r="9" fill="#d96a3a"/></svg>"""


def at(minutes_ago=0, days_ago=0, hour=None, minute=0):
    when = NOW - timedelta(minutes=minutes_ago, days=days_ago)
    if hour is not None:
        when = when.replace(hour=hour, minute=minute)
    return when.strftime("%Y-%m-%d %H:%M:%S")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def session_cookie(user):
    data = f"{user}:{int(time.time())}"
    signature = hmac.new(SECRET.encode(), data.encode(), hashlib.sha256).hexdigest()
    return base64.b64encode(f"{data}:{signature}".encode()).decode()


class World:
    """The agent server's state for one picture."""

    def __init__(self, ags, workspace):
        self.ags, self.workspace = ags, workspace
        self.n = 0

    async def reset(self):
        ags = self.ags
        for table in ("channel_messages", "channel_message_ids", "message_queue", "turn_cards"):
            await ags.db.execute(f"DELETE FROM {table}")
        await ags.db.commit()
        ags.ask_registry = ags.ask_handler.AskRegistry()
        ags.discord_outage_since = None
        ags.webhook_missing_perm.clear()
        ags.agent_states.clear()
        ags._paused_entry = lambda shard: None

    async def said(self, who, content, when, agent=None, status="sent", reason=None, files=None):
        self.n += 1
        mid = f"m{self.n}"
        await self.ags.chat.insert({
            "message_id": mid, "channel_id": GENERAL, "channel_name": "general",
            "agent": agent or "main", "author": who, "author_id": "0" if agent else "7",
            "is_bot": int(bool(agent)), "content": content, "created_at": when,
            "source": "agent" if agent else "dashboard", "status": status, "fail_reason": reason,
            "attachments": json.dumps(files) if files else None,
        })
        return mid

    async def queued(self, message_id, content, when, processed):
        await self.ags.db.execute(
            "INSERT INTO message_queue (agent, channel, channel_id, server, author, author_id, content,"
            " message_id, created_at, processed) VALUES ('main', 'general', ?, 'discord', 'Sam', '7', ?, ?, ?, ?)",
            (GENERAL, content, message_id, when, processed))
        await self.ags.db.commit()

    async def card(self, status, minutes_ago, items=(), **extra):
        tc = self.ags.turn_card
        await self.ags.persist_turn_card(tc.TurnCardState(
            turn_id="turn-1", agent="main", channel_id=GENERAL, status=status,
            title="Plan the week's dinners",
            started_at=(NOW - timedelta(minutes=minutes_ago)).timestamp(),
            items=[tc.ChecklistItem(text=t, status=s, started_at=0 if s == "done" else None,
                                    ended_at=40 if s == "done" else None) for t, s in items], **extra))

    async def conversation(self):
        photo = self.workspace / "data" / "attachments" / "0123abcd-tomato.png"
        await self.said("Sam", "Why are the lower leaves yellow?", at(days_ago=1, hour=9, minute=2), files=[
            {"filename": "tomato.png", "size": photo.stat().st_size, "content_type": "image/png",
             "local_path": str(photo)}])
        await self.said("Robin", "Most likely too much water. You logged watering on Monday, Tuesday and "
                        "Wednesday, and it rained on Wednesday. Skip two days and check that the soil is "
                        "dry a finger deep.", at(days_ago=1, hour=9, minute=3), agent="main")


STEPS = [("Read the recipes folder", "done"), ("Pick dinners without nuts", "active"),
         ("Write the shopping list", "pending")]


async def working(w):
    await w.conversation()
    await w.said("Sam", "Plan three dinners for this week, no nuts. Use what is in the recipes folder.", at(1))
    await w.card("working", 1, STEPS, last_step="Reading lemon-chicken.md")
    w.ags.agent_states["main"] = "PROCESSING"


async def ask(w):
    await w.conversation()
    await w.said("Sam", "Plan three dinners for this week, no nuts.", at(3))
    question = "Friday: fish with rice, or mushroom pasta?"
    await w.card("waiting", 2, [("Read the recipes folder", "done"), ("Pick dinners without nuts", "active")],
                 question=question)
    open_ask = w.ags.ask_registry.create(agent="main", channel_id=GENERAL, question=question,
                                         options=["Fish with rice", "Mushroom pasta"], timeout=600)
    open_ask.created_at = (NOW - timedelta(minutes=1)).timestamp()


async def first(w):
    await w.said("Robin", "Good evening, Sam. I am Robin. I can see your calendar and the recipes folder.\n"
                 "Shall I start with the meals for this week, or is there something more pressing?",
                 at(1), agent="main")


async def offline(w):
    await w.conversation()
    w.ags.discord_outage_since = NOW.replace(hour=17, minute=31).timestamp()
    await w.said("Sam", "Plan three dinners for this week, no nuts.", at(14), status="pending_discord")
    await w.card("done", 13, [(text, "done") for text, _ in STEPS],
                 ended_at=(NOW - timedelta(minutes=11)).timestamp())
    await w.said("Robin", "Monday lemon chicken, Wednesday lentil soup, Friday fish with rice. The shopping "
                 "list is in the family list.", at(10), agent="main", status="pending_discord")


async def restarting(w):
    await w.conversation()
    mid = await w.said("Sam", "Yes, use the photos.", at(14))
    await w.queued(mid, "Yes, use the photos.", at(14), 0)
    await w.said("Sam", "And add two from the summer.", at(2), status="failed",
                 reason="Discord refused it: HTTP 400")
    w.ags.agent_states["main"] = "ERROR_RECOVERY"


async def paused(w):
    await w.conversation()
    w.ags.webhook_missing_perm[GENERAL] = time.monotonic()
    w.ags._paused_entry = lambda shard: {"reason": "manual", "until": None}


async def answer_words(page):
    await page.get_by_test_id("turn-card").get_by_role("button", name="Answer…").click()


async def open_channels(page):
    await page.locator(".chat-chan-btn").click()


async def ask_to_clear(page):
    await page.get_by_role("button", name="Session: reload, clear, pause").click()
    await page.get_by_role("menuitem", name="Clear").click()


SCENES = [
    ("working", working, None, "Robin is working"),
    ("ask", ask, None, "Robin is here"),
    ("answer", ask, answer_words, "Robin is here"),
    ("first", first, None, "Robin is here"),
    ("offline", offline, None, "Discord is out of reach"),
    ("fail", restarting, None, "Robin is restarting"),
    ("channels", working, open_channels, "Robin is working"),
    ("paused", paused, None, "Robin is paused"),
    ("clear", first, ask_to_clear, "Robin is here"),
]
VIEWS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2,
              "is_mobile": True, "has_touch": True},
}


async def main(out: Path):
    from aiohttp import web
    from playwright.async_api import async_playwright

    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp)
        for d in ("config", "logs", "data/attachments"):
            (workspace / d).mkdir(parents=True, exist_ok=True)
        (workspace / "config" / "agents.yaml").write_text(AGENTS)
        (workspace / "config" / "channels.json").write_text(json.dumps(CHANNELS))
        os.environ.update(WORKSPACE_ROOT=tmp, AGENT_SERVER_TOKEN=TOKEN, OWNER_DISCORD_ID="7")
        spec = importlib.util.spec_from_file_location("ags_screens", ROOT / "bin" / "agent-server.py")
        ags = importlib.util.module_from_spec(spec)
        sys.modules["ags_screens"] = ags
        spec.loader.exec_module(ags)
        await ags.load_config()
        await ags.init_db()
        ags.AGENT_TOKENS.clear()

        server_port, web_port = free_port(), free_port()
        runner = web.AppRunner(ags.create_app(with_lifecycle=False))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", server_port).start()

        env = dict(os.environ, AGENT_SERVER_URL=f"http://127.0.0.1:{server_port}",
                   AGENT_SERVER_TOKEN=TOKEN, SESSION_SECRET=SECRET, OWNER_NAME="Sam",
                   AGENT_SERVER_DB_PATH=str(ags.DB_PATH), NEXT_TELEMETRY_DISABLED="1")
        dashboard = subprocess.Popen(
            ["npx", "next", "start", "-H", "127.0.0.1", "-p", str(web_port)], cwd=ROOT / "dashboard",
            env=env, stdout=subprocess.DEVNULL, start_new_session=True)
        world = World(ags, workspace)
        out.mkdir(parents=True, exist_ok=True)
        try:
            for _ in range(100):
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", web_port)) == 0:
                        break
                await asyncio.sleep(0.2)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                painter = await browser.new_page(viewport={"width": 300, "height": 168})
                await painter.set_content(f"<body style='margin:0'>{PLANT}</body>")
                await painter.screenshot(path=str(workspace / "data/attachments/0123abcd-tomato.png"))
                await painter.close()
                base = f"http://127.0.0.1:{web_port}"
                for view, options in VIEWS.items():
                    for name, arrange, act, state in SCENES:
                        await world.reset()
                        await arrange(world)
                        context = await browser.new_context(timezone_id="UTC", **options)
                        await context.add_cookies([{"name": "karakos_session",
                                                    "value": session_cookie("sam"), "url": base}])
                        page = await context.new_page()
                        await page.clock.set_fixed_time(NOW)
                        errors = []
                        page.on("pageerror", lambda e: errors.append(str(e)))
                        await page.goto(f"{base}/chat")
                        await page.get_by_test_id("chat-state").get_by_text(state, exact=True).wait_for()
                        await page.locator(".chat-msg").first.wait_for()
                        await page.wait_for_load_state("load")
                        if act:
                            await act(page)
                        await page.wait_for_timeout(700)
                        await page.screenshot(path=str(out / f"{name}-{view}.png"))
                        if errors:
                            raise RuntimeError(f"{name}-{view}: {errors}")
                        await context.close()
                        print(f"{name}-{view}.png")
                await browser.close()
        finally:
            os.killpg(dashboard.pid, signal.SIGTERM)
            await runner.cleanup()
            await ags.db.close()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screenshots" / "chat"))
