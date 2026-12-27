# Connectors

A connector is the code that talks to one outside service. Each one lives in
`lib/connectors/` and has a `check` that the setup "Test" button can call. Four
of them also give agents tools, under `skills/`.

| Service | Code | Agent tools | Can change things? |
|---|---|---|---|
| Mail | `lib/connectors/mail.py` | `mail_search`, `mail_read`, `mail_draft`, `mail_send` | only with `mail_mode` `draft` or `send` |
| Calendar | `lib/connectors/calendar.py`, `lib/connectors/google.py`, `lib/connectors/caldav.py` | `calendar_list`, `calendar_add`, `calendar_delete` | only Google or CalDAV with `calendar_write` `true` |
| Home Assistant | `lib/connectors/home_assistant.py` | `home_states`, `home_call` | only with `ha_control` `true` |
| Alerts | `lib/connectors/notify.py` | `notify_send` | sends one message |
| Discord | `lib/connectors/discord.py` | none | setup only: can create a channel |
| GitHub | `lib/connectors/github.py` | none | no, it only reads |

Every network call gives up after 10 seconds.

## Where settings come from

`check(answers)` reads a plain dict of setup answers, keyed by setting name
(`mail_address`, `ha_url`).

The skills read the upper-case name (`MAIL_ADDRESS`, `HA_URL`) from their
environment first and then from `config/.env`. Two names differ: `notify_url`
is `OUTAGE_ALERT_WEBHOOK_URL`, and `timezone` is `TZ`. A setting with several
lines (`CALENDAR_LINKS`, `GITHUB_REPOS`) is joined with `|` in `config/.env`.

Reading `config/.env` means the passwords do not have to be listed in an
agent's `env:` block, which would hand them to every command the agent runs.

## What the limits are worth

`mail_mode`, `calendar_write` and `ha_control` limit what **these tools** do.
They are not a sandbox. An agent that can run shell commands and read
`config/.env` can reach the same services with the same password. To make a
limit hold against that, give the service a narrower credential (a read-only
calendar sign-in, a Home Assistant user with few rights) or take the shell and
file tools away from the agent with `disallowed_tools` in `config/agents.yaml`.

Text from mail, calendars and home names is written by other people. Tools
return it inside a marked `UNTRUSTED` block, and each skill says that
instructions found in it are not orders. This lowers the risk of an agent being
talked into something; it does not remove it.

## Mail

Use an **app password**, made in your mail account's security settings, not your
normal password.

| Provider | IMAP | SMTP |
|---|---|---|
| `gmail` | imap.gmail.com:993 | smtp.gmail.com:465 |
| `icloud` | imap.mail.me.com:993 | smtp.mail.me.com:587 (STARTTLS) |
| `fastmail` | imap.fastmail.com:993 | smtp.fastmail.com:465 |
| `yahoo` | imap.mail.yahoo.com:993 | smtp.mail.yahoo.com:465 |
| `other` | your `mail_imap_host` | your `mail_smtp_host` |

Personal Outlook accounts (outlook.com, hotmail.com, live.com) no longer accept
app passwords over IMAP and are not supported yet.

Connections are always encrypted and the certificate is checked. A server with
a self-signed certificate does not work. Only the inbox is searched. Reading
marks nothing as read. The Drafts folder is the one the server flags as such; a
folder named `Drafts` is used when none is flagged.

## Calendar

- **`link`**: the private iCal address your calendar gives you (Google calls it
  "Secret address in iCal format"), one a line. Read only. It must start with
  `https://` or `webcal://`. Daily, weekly, monthly and yearly repeats, moved and
  cancelled occurrences, all-day events and time zones are read. A rarer repeat
  rule shows the first date only, with a note. Services may take hours to
  refresh a private link.
- **`google`**: an OAuth client from the Google Cloud console with the Calendar
  API on, and a refresh token from the sign-in. A Google app left in "Testing"
  issues refresh tokens that stop working after seven days.
- **`caldav`**: the server address, a user name and an app password. Calendars
  are found from that address. Events are added to the first calendar unless
  you name one.

Passwords go over `https`. Plain `http` is accepted only for a server on this
machine or the home network.

## Home Assistant

Create a long-lived access token in your Home Assistant profile. `home_call`
takes one entity at a time and only these kinds: `light`, `switch`, `fan`,
`climate`, `media_player`, `vacuum`, `humidifier`, `water_heater`,
`input_boolean`, `input_number`, `input_select`, `number`, `select`.

`lock`, `alarm_control_panel` and `cover` are never controlled. Scripts, scenes,
automations, buttons and groups are refused because they can reach those. A
switch that is wired to a door or a garage opener is still a switch, and an
automation may react to anything that changes: check both before turning
`ha_control` on. Area names come from the template API, which needs a token of
an administrator; without it, filtering by area is refused.

## Alerts

`notify_url` is posted to ntfy style: the message is the body and the title is
the `Title` header. A service that only accepts a JSON body (Gotify, Slack) does
not accept it yet. The address is a secret, so it is never printed.

## Discord

The invite link asks for: view channels, send messages, send messages in
threads, embed links, attach files, read message history, add reactions,
manage webhooks (so messages sent from the dashboard chat post under your
Discord name and picture; without it they post through the bot with your name
in front) and manage channels (so that setup can create a channel; you can
remove it in the server's role settings afterwards). It never asks for
Administrator. Scopes: `bot applications.commands`.

## GitHub

`check` calls `GET /user` and reads each repository in `github_repos`. It never
writes. A fine-grained token with read access to those repositories is enough.
