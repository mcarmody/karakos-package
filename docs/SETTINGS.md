# Installer Settings

This file is generated from `lib/settings_schema.py` by
`bin/gen-settings-doc.py`. Do not edit it by hand.

All answers are strings. Booleans are `true` or `false`. Multiline values
are joined with `|` in `config/.env`. A field whose condition is not met is
neither required nor validated.

## Names and place

What to call your assistant, and what it should call you.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `system_name` | Name for your assistant | `text` | yes |  | `SYSTEM_NAME` | People in your home will use this name. |
| `owner_name` | Your name | `text` | yes |  | `OWNER_NAME` | How the assistant addresses you (for example, Alex). |
| `timezone` | Time zone | `timezone` | no |  | `TZ` | Taken from this computer. Change it if it is wrong. |
| `location` | City and region | `text` | no |  | `HOME_LOCATION` | For weather and local questions. |

## Claude

Karakos thinks with Claude, on your own plan.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `claude_oauth_token` | Claude token | `secret` | no |  | `CLAUDE_CODE_OAUTH_TOKEN` | Secret. Made with the command: claude setup-token |
| `primary_model` | Model for your assistant | `choice` | no | `sonnet` | (placed by setup) | Model used for your main assistant. |
| `monitor_model` | Model for the monitor | `choice` | no | `haiku` | (placed by setup) | The monitor does small, frequent checks. |

## Discord (test connector: `discord`)

Discord is where you talk with your assistant.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `discord_bot_token` | Bot token | `secret` | yes |  | `DISCORD_BOT_TOKEN_PRIMARY` | Secret. Bot token from the Discord developer portal. |
| `discord_bot_id` | Bot ID | `snowflake` | yes |  | `DISCORD_BOT_ID_PRIMARY` | Numeric user ID of your Discord bot (15 to 25 digits). |
| `discord_server_id` | Server ID | `snowflake` | yes |  | `DISCORD_SERVER_ID` | Numeric ID of your Discord server (15 to 25 digits). |
| `channel_general` | General channel ID | `snowflake` | yes |  | `DISCORD_CHANNEL_GENERAL` | Main chat channel where your assistant replies. |
| `channel_signals` | Signals channel ID | `snowflake` | yes |  | `DISCORD_CHANNEL_SIGNALS` | Channel for startup messages, alerts and status updates. |
| `channel_staff` | Staff channel ID | `snowflake` | no |  | (placed by setup) | Optional channel for internal agent coordination. |
| `owner_discord_id` | Your Discord user ID | `snowflake` | yes |  | `OWNER_DISCORD_ID` | Numeric ID of your own Discord account (15 to 25 digits). |

## Agents

Karakos starts with two agents. You can add two more.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `primary_agent_name` | Name of the main agent | `text` | no |  | (placed by setup) | Leave blank to use the system name. |
| `monitor_agent_name` | Name of the monitor | `text` | no | `monitor` | (placed by setup) | Must differ from the primary agent and cannot be relay, scheduler, mcp-tools or server. |
| `builder_enabled` | Builder | `bool` | no | `false` | (placed by setup) | An agent that writes code when you ask for a change. |
| `reviewer_enabled` | Reviewer | `bool` | no | `false` | (placed by setup) | An agent that checks the builder's work. |

## Spending limits

The agents stop when they reach a limit.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `cost_daily_limit` | Daily limit | `money` | no | `25.00` | `COST_DAILY_LIMIT` | Stop starting new turns after this much spend in a day. |
| `cost_monthly_limit` | Monthly limit | `money` | no | `500.00` | `COST_MONTHLY_LIMIT` | Stop starting new turns after this much spend in a month. |
| `cost_warning_threshold` | Warn at this share of a limit | `text` | no | `0.75` | `COST_WARNING_THRESHOLD` | Advanced. 0.75 means 75 percent. |
| `max_concurrent_builders` | Builders at the same time | `int` | no | `1` | `MAX_CONCURRENT_BUILDERS` | Advanced. Number of builder tasks allowed to run at the same time. |
| `max_concurrent_reviewers` | Reviewers at the same time | `int` | no | `2` | `MAX_CONCURRENT_REVIEWERS` | Advanced. Number of reviewer tasks allowed to run at the same time. |

## Mail (optional, test connector: `mail`)

Let Karakos read your mail, and write if you allow it.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `mail_provider` | Mail provider | `choice` | no | `none` | `MAIL_PROVIDER` | Personal Outlook accounts are not supported yet. |
| `mail_address` | Mail address | `email` | no |  | `MAIL_ADDRESS` | Shown when `mail_provider` in (gmail, icloud, fastmail, yahoo, other). The address your assistant connects to. |
| `mail_password` | App password | `secret` | no |  | `MAIL_PASSWORD` | Secret. Shown when `mail_provider` in (gmail, icloud, fastmail, yahoo, other). Use an app password, not your normal password. Gmail: https://myaccount.google.com/apppasswords, iCloud: https://account.apple.com/, Fastmail: https://app.fastmail.com/settings/security/tokens. |
| `mail_imap_host` | IMAP server | `text` | no |  | `MAIL_IMAP_HOST` | Shown when `mail_provider` = `other`. Incoming mail server hostname. |
| `mail_imap_port` | IMAP port | `int` | no | `993` | `MAIL_IMAP_PORT` | Shown when `mail_provider` = `other`. Incoming mail server port (usually 993). |
| `mail_smtp_host` | SMTP server | `text` | no |  | `MAIL_SMTP_HOST` | Shown when `mail_provider` = `other`. Outgoing mail server hostname. |
| `mail_smtp_port` | SMTP port | `int` | no | `465` | `MAIL_SMTP_PORT` | Shown when `mail_provider` = `other`. Outgoing mail server port (usually 465 for SSL or 587 for STARTTLS). |
| `mail_mode` | What Karakos may do | `choice` | no | `read` | `MAIL_MODE` | Shown when `mail_provider` in (gmail, icloud, fastmail, yahoo, other). Control whether the assistant can only read, create drafts, or send mail. |

## Calendar (optional, test connector: `calendar`)

Let Karakos see what is planned.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `calendar_mode` | How to connect | `choice` | no | `none` | `CALENDAR_MODE` | How your assistant reads your calendar. |
| `calendar_links` | Private calendar addresses | `multiline` | no |  | `CALENDAR_LINKS` | Secret. Shown when `calendar_mode` = `link`. One iCal address on each line. Anyone who has the address can read the calendar. |
| `google_client_id` | Client ID | `text` | no |  | `GOOGLE_CLIENT_ID` | Shown when `calendar_mode` = `google`. From Google Cloud console credentials page. |
| `google_client_secret` | Client secret | `secret` | no |  | `GOOGLE_CLIENT_SECRET` | Secret. Shown when `calendar_mode` = `google`. Client secret for your Google OAuth credentials. |
| `google_refresh_token` | Google sign-in | `secret` | no |  | `GOOGLE_REFRESH_TOKEN` | Secret. Shown when `calendar_mode` = `google`. Filled automatically after signing in with Google. |
| `google_calendar_id` | Calendar ID | `text` | no | `primary` | `GOOGLE_CALENDAR_ID` | Shown when `calendar_mode` = `google`. primary is your main calendar. |
| `caldav_url` | CalDAV address | `url` | no |  | `CALDAV_URL` | Shown when `calendar_mode` = `caldav`. Full http or https address of your CalDAV server. |
| `caldav_user` | User name | `text` | no |  | `CALDAV_USER` | Shown when `calendar_mode` = `caldav`. Username for your CalDAV server. |
| `caldav_password` | Password | `secret` | no |  | `CALDAV_PASSWORD` | Secret. Shown when `calendar_mode` = `caldav`. Password or app password for your CalDAV server. |
| `calendar_write` | Add and remove events | `bool` | no | `false` | `CALENDAR_WRITE` | Shown when `calendar_mode` in (google, caldav). Off: Karakos can only look. |

## Home Assistant (optional, test connector: `home_assistant`)

Let Karakos see your home, and switch things if you allow it.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `ha_url` | Home Assistant address | `url` | no |  | `HA_URL` | Base http or https URL of your Home Assistant instance. |
| `ha_token` | Access token | `secret` | no |  | `HA_TOKEN` | Secret. In Home Assistant, open your profile, then Security, then Long-lived access tokens. |
| `ha_control` | Switch devices | `bool` | no | `false` | `HA_CONTROL` | Off: Karakos can only look. |

## Alerts (optional, test connector: `notify`)

A message on your phone when Karakos cannot reach Discord.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `notify_url` | Alert address | `secret` | no |  | `OUTAGE_ALERT_WEBHOOK_URL` | Secret. An ntfy address, or a webhook that takes plain text. |
| `outage_alert_after_s` | Wait before the alert | `int` | no | `300` | `OUTAGE_ALERT_AFTER_S` | Advanced. Seconds an outage must last before sending an alert. |

## GitHub (optional, test connector: `github`)

Let Karakos read your repositories.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `github_token` | Access token | `secret` | no |  | `GITHUB_TOKEN` | Secret. Personal access token for GitHub API access. |
| `github_repos` | Repositories | `multiline` | no |  | `GITHUB_REPOS` | One on each line, as owner/name. |

## Memory (optional)

The standard values suit most homes.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `memory_max_episodes` | Conversations remembered per day | `int` | no | `0` | `MEMORY_MAX_EPISODES` | Advanced. The nightly pass keeps the fullest ones. 0 means no limit. |
| `memory_decay_rate` | Forgetting rate | `text` | no | `0.25` | `MEMORY_DECAY_RATE` | Advanced. 0 never forgets. 1 forgets quickly. |
| `message_retention_days` | Keep messages for | `int` | no | `90` | `MESSAGE_RETENTION_DAYS` | Advanced. Days to keep stored message logs. |
| `tool_audit_retention_days` | Keep the activity log for | `int` | no | `30` | `TOOL_AUDIT_RETENTION_DAYS` | Advanced. Days to keep stored tool audit records. |

## Network (optional)

Where the dashboard answers.

| Key | Label | Type | Required | Default | Env | Notes |
|---|---|---|---|---|---|---|
| `dashboard_port` | Dashboard port | `int` | no | `3000` | `DASHBOARD_PORT` | TCP port for the web dashboard (1 to 65535). |
| `agent_server_port` | Agent server port | `int` | no | `18791` | `AGENT_SERVER_PORT` | Advanced. Internal TCP port for the agent server (1 to 65535). |
| `dashboard_lan` | Open the dashboard from other devices | `bool` | no | `false` | `DASHBOARD_BIND` | Phones and computers on your home network can then reach it with the password. |
