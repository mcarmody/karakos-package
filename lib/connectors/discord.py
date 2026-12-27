"""The Discord calls setup needs: the bot, its servers and channels, the invite."""
from __future__ import annotations

import json
import re
import urllib.parse

from . import CheckResult, ConnectorError, checked, one_line, request

API = "https://discord.com/api/v10"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
# applications.commands: bin/register-discord-commands.py registers slash commands.
SCOPES = ("bot", "applications.commands")

# What the invite asks for. Never Administrator.
PERMISSIONS = {
    # bin/relay.py: see the channels it listens in
    "VIEW_CHANNEL": 1 << 10,
    # bin/relay.py command replies, lib/outbox.py delivery, the ask message with its buttons
    "SEND_MESSAGES": 1 << 11,
    # bin/relay.py routes messages in threads; lib/outbox.py posts replies there
    "SEND_MESSAGES_IN_THREADS": 1 << 38,
    # lib/outbox.py embed blocks; bin/ask.py posts each question as an embed
    "EMBED_LINKS": 1 << 14,
    # lib/outbox.py attachments; bin/ask.py visuals
    "ATTACH_FILES": 1 << 15,
    # bin/relay.py fetches replied-to, edited and reacted-to messages
    "READ_MESSAGE_HISTORY": 1 << 16,
    # bin/ask.py number reactions beside the buttons; reaction replies
    "ADD_REACTIONS": 1 << 6,
    # lib/connectors/discord.py create_channel, used during setup
    "MANAGE_CHANNELS": 1 << 4,
    # lib/chat_mirror.py posts dashboard chat messages under the owner's name
    "MANAGE_WEBHOOKS": 1 << 29,
}

# Application flags that mean the Message Content Intent is switched on.
_CONTENT_FLAGS = (1 << 18) | (1 << 19)
_TEXT_CHANNEL = 0
_SNOWFLAKE = re.compile(r"[0-9]{1,25}")


def _call(token: str, method: str, path: str, body=None):
    token = (token or "").strip().removeprefix("Bot ").strip()
    if not token:
        raise ConnectorError("Enter the bot token.")
    headers = {"Authorization": f"Bot {token}",
               "User-Agent": "DiscordBot (https://github.com/mcarmody/karakos-package, 2)"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    response = request(method, API + path, headers=headers, body=body, plain_http="loopback")
    if response.status in (200, 201):
        return response.json()
    message = {401: "Discord refused the bot token. Copy it again from the Developer Portal.",
               403: "Discord does not allow the bot to do that. Check its permissions.",
               404: "Discord could not find that. Is the bot in the server?",
               429: "Discord asked us to slow down. Try again in a moment."}
    raise ConnectorError(message.get(response.status,
                                     f"Discord refused the request (error {response.status})."))


def _id(value, what: str) -> str:
    value = str(value or "").strip()
    if not _SNOWFLAKE.fullmatch(value):
        raise ConnectorError(f"The {what} ID must be a number.")
    return value


def bot(token) -> dict:
    me = _call(token, "GET", "/users/@me")
    application = _call(token, "GET", "/applications/@me")
    avatar = str(me.get("avatar") or "")
    url = (f"https://cdn.discordapp.com/avatars/{me['id']}/{avatar}.png"
           if re.fullmatch(r"[A-Za-z0-9_]+", avatar) else "")
    return {"bot_id": str(me["id"]), "name": one_line(me.get("username"), 100), "avatar_url": url,
            "message_content_intent": bool(int(application.get("flags") or 0) & _CONTENT_FLAGS)}


def permission_bits() -> int:
    bits = 0
    for value in PERMISSIONS.values():
        bits |= value
    return bits


def invite_url(bot_id) -> str:
    query = urllib.parse.urlencode({"client_id": _id(bot_id, "bot"), "scope": " ".join(SCOPES),
                                    "permissions": permission_bits()},
                                   quote_via=urllib.parse.quote)
    return f"{AUTHORIZE_URL}?{query}"


def guilds(token) -> list:
    return [{"id": str(g["id"]), "name": one_line(g.get("name"), 100)}
            for g in _call(token, "GET", "/users/@me/guilds")]


def channels(token, guild) -> list:
    """The text channels of one server, in the order Discord shows them."""
    found = _call(token, "GET", f"/guilds/{_id(guild, 'server')}/channels")
    found = sorted((c for c in found if c.get("type") == _TEXT_CHANNEL),
                   key=lambda c: c.get("position") or 0)
    return [{"id": str(c["id"]), "name": one_line(c.get("name"), 100)} for c in found]


def create_channel(token, guild, name) -> dict:
    name = one_line(name, 100).lstrip("#")
    if not name:
        raise ConnectorError("Give the channel a name.")
    made = _call(token, "POST", f"/guilds/{_id(guild, 'server')}/channels",
                 {"name": name, "type": _TEXT_CHANNEL})
    return {"id": str(made["id"]), "name": one_line(made.get("name"), 100)}


def guild_owner(token, guild) -> dict:
    owner = _id(_call(token, "GET", f"/guilds/{_id(guild, 'server')}").get("owner_id"), "owner")
    user = _call(token, "GET", f"/users/{owner}")
    return {"id": owner, "name": one_line(user.get("global_name") or user.get("username"), 100)}


@checked
def check(answers) -> CheckResult:
    token = answers.get("discord_bot_token")
    me = bot(token)
    details = {"name": me["name"], "bot_id": me["bot_id"]}
    wanted = str(answers.get("discord_bot_id") or "").strip()
    if wanted and wanted != me["bot_id"]:
        return CheckResult(False, "The bot ID does not belong to this token.", details)
    if not me["message_content_intent"]:
        return CheckResult(False, "Turn on Message Content Intent for the bot in the Discord "
                                  "Developer Portal, under Bot.", details)
    server = str(answers.get("discord_server_id") or "").strip()
    if server:
        if server not in {g["id"] for g in guilds(token)}:
            return CheckResult(False, "The bot is not in that server yet. Open the invite "
                                      "link and add it.", details)
        visible = {c["id"] for c in channels(token, server)}
        for key, label in (("channel_general", "general"), ("channel_signals", "signals"),
                           ("channel_staff", "staff")):
            chosen = str(answers.get(key) or "").strip()
            if chosen and chosen not in visible:
                return CheckResult(False, f"The {label} channel was not found in that server.",
                                   details)
    return CheckResult(True, f"Connected. The bot is {me['name']}.", details)
