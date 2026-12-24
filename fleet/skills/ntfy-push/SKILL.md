---
name: ntfy-push
description: "Urgent push to the principal's phone via ntfy.sh, and recent-alert listing. Use when a service is down or Discord may be down; routine status stays on Discord."
---

# ntfy-push — Mobile Push Notifications

Send a push notification straight to the principal's phone via ntfy.sh. Discord-independent — works when the relay is down, at 3am, from any cron job or script.

## When to use

Urgent, time-sensitive alerts that don't need a thread: disk full, service down, overnight build failed, Herald caught something hot. NOT for routine status — that stays on Discord/digest. Respect notification cadence: this is the loud channel.

## How

```bash
~/.karakos/workspace/skills/ntfy-push/scripts/push.sh -t "Title" -p urgent -g warning "message body"
```

- `-t` title (default "Karakos")
- `-p` priority: min|low|default|high|urgent
- `-g` tags, comma-separated (ntfy emoji shortcodes: warning, rotating_light, house, white_check_mark)

After a successful ntfy push, `push.sh` also sends the same title and message to the ANNATAR app through `bin/annatar-push.py --send` (admin, no state). That is best effort: a hub that is down or unreachable is logged to `logs/annatar-push.log` and never fails the ntfy call. The hub runs on the Pi only, so an alert pushed from a desktop host reaches ntfy but not the app.

From an agent session, the `ntfy` MCP server (registered 2026-07-10, available after session restart) exposes the same send as a tool.

## Glance the channel (read side)

`fetch.sh` polls the same topic and prints a one-line-per-alert summary of what
fired to the principal's phone while the relay/agent was away — situational awareness for
boot / context-recovery, independent of Discord.

```bash
~/.karakos/workspace/skills/ntfy-push/scripts/fetch.sh            # last 12h, up to 8
~/.karakos/workspace/skills/ntfy-push/scripts/fetch.sh -q -s 6h   # quiet if empty (for hooks)
```

- `-s SINCE` window — **must be ≤ 12h**; ntfy.sh caches ~12h for free topics and
  errors past that.
- `-n LIMIT` max messages (default 8).
- `-q` quiet-if-empty: prints nothing and exits 0 on a healthy (empty) channel —
  the mode for a boot hook that should stay silent unless something fired.

On an empty channel it prints "Channel healthy." and exits 0; a fetch/parse
failure exits 1.

## Wiring

- Topic (secret): the topic file that `scripts/push.sh` reads. Treat it like a credential; anyone with the topic name can read/post it on ntfy.sh.
- Server: public ntfy.sh (no account). If this ever carries sensitive content, move to self-hosted ntfy behind Tailscale and update `NTFY_URL` in `.mcp.json` + this script.
- The principal's side: ntfy app (iOS/Android) subscribed to the topic. Until he subscribes, pushes go nowhere.
- MCP registration: `ntfy` server in `.mcp.json`, binary `~/.npm-global/bin/ntfy-me-mcp`, env `NTFY_URL`/`NTFY_TOPIC`.

## Rotation

If the topic leaks: generate a new one (long and random), write to the secret file, update `NTFY_TOPIC` in `.mcp.json`, re-subscribe the phone.
