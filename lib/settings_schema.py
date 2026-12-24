"""Single source of truth for Karakos installer settings.

Used by the answers file (``lib/setup_answers.py``), the ``config/.env`` writer
(``lib/setup_env.py``), the terminal wizard and the browser wizard.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    help: str = ""
    type: str = "text"      # text secret snowflake money int bool choice url email timezone multiline
    required: bool = False
    default: str = ""
    env: str = ""           # variable in config/.env; "" when setup.sh places it elsewhere
    choices: tuple = ()     # ((value, label), ...)
    advanced: bool = False
    show_if: tuple = ()     # (key, value) or (key, (v1, v2))
    link: str = ""          # where the user gets this value


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    intro: str
    fields: tuple
    optional: bool = False
    check: str = ""         # connector name for the "Test" button


MODEL_CHOICES = (
    ("opus", "Opus"),
    ("sonnet", "Sonnet"),
    ("haiku", "Haiku"),
)

MAIL_PROVIDERS_ACTIVE = ("gmail", "icloud", "fastmail", "yahoo", "other")

MAIL_PROVIDER_PRESETS = {
    "gmail": {
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "smtp_tls": "ssl",
        "link": "https://myaccount.google.com/apppasswords",
    },
    "icloud": {
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "smtp_tls": "starttls",
        "link": "https://account.apple.com/",
    },
    "fastmail": {
        "imap_host": "imap.fastmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.fastmail.com",
        "smtp_port": 465,
        "smtp_tls": "ssl",
        "link": "https://app.fastmail.com/settings/security/tokens",
    },
    "yahoo": {
        "imap_host": "imap.mail.yahoo.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.yahoo.com",
        "smtp_port": 465,
        "smtp_tls": "ssl",
        "link": "",
    },
}

SECTIONS: tuple[Section, ...] = (
    Section(
        id="basics",
        title="Basics",
        intro="Name your assistant and tell it who you are and where you live.",
        fields=(
            Field(
                key="system_name",
                label="System name",
                help="The name of your assistant system (for example, Hearth).",
                type="text",
                required=True,
                env="SYSTEM_NAME",
            ),
            Field(
                key="owner_name",
                label="Your name",
                help="How the assistant addresses you (for example, Alex).",
                type="text",
                required=True,
                env="OWNER_NAME",
            ),
            Field(
                key="timezone",
                label="Time zone",
                help="IANA time zone name such as America/Los_Angeles. Leave blank to use the host time zone.",
                type="timezone",
                default="",
                env="TZ",
            ),
            Field(
                key="location",
                label="Location",
                help="City, region (for local time and context).",
                type="text",
                default="",
                env="HOME_LOCATION",
            ),
        ),
    ),
    Section(
        id="claude",
        title="Claude",
        intro="Connect your Anthropic account and choose the default models.",
        fields=(
            Field(
                key="claude_oauth_token",
                label="Claude OAuth token",
                help="Optional. Used instead of an interactive 'claude login' session.",
                type="secret",
                default="",
                env="CLAUDE_CODE_OAUTH_TOKEN",
            ),
            Field(
                key="primary_model",
                label="Primary agent model",
                help="Model used for your main assistant.",
                type="choice",
                default="sonnet",
                choices=MODEL_CHOICES,
                env="",
            ),
            Field(
                key="monitor_model",
                label="Monitor agent model",
                help="Model used for background health monitoring.",
                type="choice",
                default="haiku",
                choices=MODEL_CHOICES,
                env="",
            ),
        ),
    ),
    Section(
        id="discord",
        title="Discord",
        intro="Connect your Discord bot and choose the channels it listens to.",
        check="discord",
        fields=(
            Field(
                key="discord_bot_token",
                label="Discord bot token",
                help="Bot token from the Discord developer portal.",
                type="secret",
                required=True,
                env="DISCORD_BOT_TOKEN_PRIMARY",
                link="https://discord.com/developers/applications",
            ),
            Field(
                key="discord_bot_id",
                label="Discord bot user ID",
                help="Numeric user ID of your Discord bot (15 to 25 digits).",
                type="snowflake",
                required=True,
                env="DISCORD_BOT_ID_PRIMARY",
                link="https://discord.com/developers/applications",
            ),
            Field(
                key="discord_server_id",
                label="Discord server ID",
                help="Numeric ID of your Discord server (15 to 25 digits).",
                type="snowflake",
                required=True,
                env="DISCORD_SERVER_ID",
            ),
            Field(
                key="channel_general",
                label="General channel ID",
                help="Main chat channel where your assistant replies.",
                type="snowflake",
                required=True,
                env="DISCORD_CHANNEL_GENERAL",
            ),
            Field(
                key="channel_signals",
                label="Signals channel ID",
                help="Channel for startup messages, alerts and status updates.",
                type="snowflake",
                required=True,
                env="DISCORD_CHANNEL_SIGNALS",
            ),
            Field(
                key="channel_staff",
                label="Staff-comms channel ID",
                help="Optional channel for internal agent coordination.",
                type="snowflake",
                default="",
                env="",
            ),
            Field(
                key="owner_discord_id",
                label="Your Discord user ID",
                help="Numeric ID of your own Discord account (15 to 25 digits).",
                type="snowflake",
                required=True,
                env="OWNER_DISCORD_ID",
            ),
        ),
    ),
    Section(
        id="agents",
        title="Agents",
        intro="Name your primary and monitor agents, and choose optional helper agents.",
        fields=(
            Field(
                key="primary_agent_name",
                label="Primary agent name",
                help="Leave blank to use the system name.",
                type="text",
                default="",
                env="",
            ),
            Field(
                key="monitor_agent_name",
                label="Monitor agent name",
                help="Must differ from the primary agent and cannot be relay, scheduler, mcp-tools or server.",
                type="text",
                default="monitor",
                env="",
            ),
            Field(
                key="builder_enabled",
                label="Enable builder agent",
                help="Register a builder agent for coding tasks.",
                type="bool",
                default="false",
                env="",
            ),
            Field(
                key="reviewer_enabled",
                label="Enable reviewer agent",
                help="Register a reviewer agent for code review tasks.",
                type="bool",
                default="false",
                env="",
            ),
        ),
    ),
    Section(
        id="limits",
        title="Cost and concurrency",
        intro="Set spending caps and how many worker agents can run at once.",
        fields=(
            Field(
                key="cost_daily_limit",
                label="Daily spend limit (USD)",
                help="Stop starting new turns after this much spend in a day.",
                type="money",
                default="25.00",
                env="COST_DAILY_LIMIT",
            ),
            Field(
                key="cost_monthly_limit",
                label="Monthly spend limit (USD)",
                help="Stop starting new turns after this much spend in a month.",
                type="money",
                default="500.00",
                env="COST_MONTHLY_LIMIT",
            ),
            Field(
                key="cost_warning_threshold",
                label="Cost warning threshold",
                help="Fraction of the limit (0 to 1) at which a warning is posted.",
                type="text",
                default="0.75",
                advanced=True,
                env="COST_WARNING_THRESHOLD",
            ),
            Field(
                key="max_concurrent_builders",
                label="Max concurrent builders",
                help="Number of builder tasks allowed to run at the same time.",
                type="int",
                default="1",
                advanced=True,
                env="MAX_CONCURRENT_BUILDERS",
            ),
            Field(
                key="max_concurrent_reviewers",
                label="Max concurrent reviewers",
                help="Number of reviewer tasks allowed to run at the same time.",
                type="int",
                default="2",
                advanced=True,
                env="MAX_CONCURRENT_REVIEWERS",
            ),
        ),
    ),
    Section(
        id="mail",
        title="Email",
        intro="Optional. Connect an email account using IMAP and SMTP with an app password.",
        optional=True,
        check="mail",
        fields=(
            Field(
                key="mail_provider",
                label="Email provider",
                help=(
                    "Choose your provider preset, or Other for custom IMAP/SMTP servers. "
                    "Personal Outlook accounts no longer accept app passwords over IMAP "
                    "and are not supported yet."
                ),
                type="choice",
                default="none",
                choices=(
                    ("none", "None"),
                    ("gmail", "Gmail"),
                    ("icloud", "iCloud"),
                    ("fastmail", "Fastmail"),
                    ("yahoo", "Yahoo"),
                    ("other", "Other IMAP/SMTP"),
                ),
                env="MAIL_PROVIDER",
            ),
            Field(
                key="mail_address",
                label="Email address",
                help="The address your assistant connects to.",
                type="email",
                show_if=("mail_provider", MAIL_PROVIDERS_ACTIVE),
                env="MAIL_ADDRESS",
            ),
            Field(
                key="mail_password",
                label="App password",
                help=(
                    "Use an app password, not your normal password. "
                    "Gmail: https://myaccount.google.com/apppasswords, "
                    "iCloud: https://account.apple.com/, "
                    "Fastmail: https://app.fastmail.com/settings/security/tokens."
                ),
                type="secret",
                show_if=("mail_provider", MAIL_PROVIDERS_ACTIVE),
                env="MAIL_PASSWORD",
                link="https://myaccount.google.com/apppasswords",
            ),
            Field(
                key="mail_imap_host",
                label="IMAP host",
                help="Incoming mail server hostname.",
                type="text",
                show_if=("mail_provider", "other"),
                env="MAIL_IMAP_HOST",
            ),
            Field(
                key="mail_imap_port",
                label="IMAP port",
                help="Incoming mail server port (usually 993).",
                type="int",
                default="993",
                show_if=("mail_provider", "other"),
                env="MAIL_IMAP_PORT",
            ),
            Field(
                key="mail_smtp_host",
                label="SMTP host",
                help="Outgoing mail server hostname.",
                type="text",
                show_if=("mail_provider", "other"),
                env="MAIL_SMTP_HOST",
            ),
            Field(
                key="mail_smtp_port",
                label="SMTP port",
                help="Outgoing mail server port (usually 465 for SSL or 587 for STARTTLS).",
                type="int",
                default="465",
                show_if=("mail_provider", "other"),
                env="MAIL_SMTP_PORT",
            ),
            Field(
                key="mail_mode",
                label="Mail access mode",
                help="Control whether the assistant can only read, create drafts, or send mail.",
                type="choice",
                default="read",
                choices=(
                    ("read", "Read only"),
                    ("draft", "Read and draft"),
                    ("send", "Read, draft and send"),
                ),
                show_if=("mail_provider", MAIL_PROVIDERS_ACTIVE),
                env="MAIL_MODE",
            ),
        ),
    ),
    Section(
        id="calendar",
        title="Calendar",
        intro="Optional. Connect a private iCal link, Google Calendar or CalDAV.",
        optional=True,
        check="calendar",
        fields=(
            Field(
                key="calendar_mode",
                label="Calendar connection",
                help="How your assistant reads your calendar.",
                type="choice",
                default="none",
                choices=(
                    ("none", "None"),
                    ("link", "Private iCal link"),
                    ("google", "Google Calendar"),
                    ("caldav", "CalDAV"),
                ),
                env="CALENDAR_MODE",
            ),
            Field(
                key="calendar_links",
                label="Private iCal links",
                help="One private iCal address per line. Treat these links as secrets.",
                type="multiline",
                show_if=("calendar_mode", "link"),
                env="CALENDAR_LINKS",
            ),
            Field(
                key="google_client_id",
                label="Google OAuth client ID",
                help="From Google Cloud console credentials page.",
                type="text",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CLIENT_ID",
                link="https://console.cloud.google.com/apis/credentials",
            ),
            Field(
                key="google_client_secret",
                label="Google OAuth client secret",
                help="Client secret for your Google OAuth credentials.",
                type="secret",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CLIENT_SECRET",
            ),
            Field(
                key="google_refresh_token",
                label="Google refresh token",
                help="Filled automatically after signing in with Google.",
                type="secret",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_REFRESH_TOKEN",
            ),
            Field(
                key="google_calendar_id",
                label="Google calendar ID",
                help="Calendar ID to use (default: primary).",
                type="text",
                default="primary",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CALENDAR_ID",
            ),
            Field(
                key="caldav_url",
                label="CalDAV URL",
                help="Full http or https address of your CalDAV server.",
                type="url",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_URL",
            ),
            Field(
                key="caldav_user",
                label="CalDAV username",
                help="Username for your CalDAV server.",
                type="text",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_USER",
            ),
            Field(
                key="caldav_password",
                label="CalDAV password",
                help="Password or app password for your CalDAV server.",
                type="secret",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_PASSWORD",
            ),
            Field(
                key="calendar_write",
                label="Allow calendar writes",
                help="Let the assistant create or edit events (Google and CalDAV only).",
                type="bool",
                default="false",
                show_if=("calendar_mode", ("google", "caldav")),
                env="CALENDAR_WRITE",
            ),
        ),
    ),
    Section(
        id="home_assistant",
        title="Home Assistant",
        intro="Optional. Connect a Home Assistant server with a long-lived access token.",
        optional=True,
        check="home_assistant",
        fields=(
            Field(
                key="ha_url",
                label="Home Assistant URL",
                help="Base http or https URL of your Home Assistant instance.",
                type="url",
                default="",
                env="HA_URL",
            ),
            Field(
                key="ha_token",
                label="Long-lived access token",
                help="Create one on your Home Assistant profile page.",
                type="secret",
                default="",
                env="HA_TOKEN",
                link="https://developers.home-assistant.io/docs/auth_api/#long-lived-access-token",
            ),
            Field(
                key="ha_control",
                label="Allow device control",
                help="Let the assistant turn devices on/off and call services. Off means read-only.",
                type="bool",
                default="false",
                env="HA_CONTROL",
            ),
        ),
    ),
    Section(
        id="alerts",
        title="Outage alerts",
        intro="Optional. Send a warning when Discord stays down or messages stop posting.",
        optional=True,
        check="notify",
        fields=(
            Field(
                key="notify_url",
                label="Alert webhook URL",
                help="An ntfy, Gotify or plain-text webhook address.",
                type="secret",
                default="",
                env="OUTAGE_ALERT_WEBHOOK_URL",
            ),
            Field(
                key="outage_alert_after_s",
                label="Alert delay (seconds)",
                help="Seconds an outage must last before sending an alert.",
                type="int",
                default="300",
                advanced=True,
                env="OUTAGE_ALERT_AFTER_S",
            ),
        ),
    ),
    Section(
        id="github",
        title="GitHub",
        intro="Optional. Connect a GitHub token and list repositories to work with.",
        optional=True,
        check="github",
        fields=(
            Field(
                key="github_token",
                label="GitHub token",
                help="Personal access token for GitHub API access.",
                type="secret",
                default="",
                env="GITHUB_TOKEN",
            ),
            Field(
                key="github_repos",
                label="Repositories",
                help="One repository per line in owner/name format.",
                type="multiline",
                default="",
                env="GITHUB_REPOS",
            ),
        ),
    ),
    Section(
        id="memory",
        title="Memory and retention",
        intro="Optional tuning for graph memory and database retention.",
        optional=True,
        fields=(
            Field(
                key="memory_max_episodes",
                label="Max episodes per recall",
                help="Maximum memory episodes included in recall.",
                type="int",
                default="15",
                advanced=True,
                env="MEMORY_MAX_EPISODES",
            ),
            Field(
                key="memory_decay_rate",
                label="Memory decay rate",
                help="Rate at which unused memories decay over time.",
                type="text",
                default="0.25",
                advanced=True,
                env="MEMORY_DECAY_RATE",
            ),
            Field(
                key="message_retention_days",
                label="Message retention (days)",
                help="Days to keep stored message logs.",
                type="int",
                default="90",
                advanced=True,
                env="MESSAGE_RETENTION_DAYS",
            ),
            Field(
                key="tool_audit_retention_days",
                label="Tool audit retention (days)",
                help="Days to keep stored tool audit records.",
                type="int",
                default="30",
                advanced=True,
                env="TOOL_AUDIT_RETENTION_DAYS",
            ),
        ),
    ),
    Section(
        id="network",
        title="Network",
        intro="Optional port settings and local network access for the dashboard.",
        optional=True,
        fields=(
            Field(
                key="dashboard_port",
                label="Dashboard port",
                help="TCP port for the web dashboard (1 to 65535).",
                type="int",
                default="3000",
                env="DASHBOARD_PORT",
            ),
            Field(
                key="agent_server_port",
                label="Agent server port",
                help="Internal TCP port for the agent server (1 to 65535).",
                type="int",
                default="18791",
                advanced=True,
                env="AGENT_SERVER_PORT",
            ),
            Field(
                key="dashboard_lan",
                label="Allow LAN access to dashboard",
                help="Bind the dashboard to 0.0.0.0 instead of 127.0.0.1 (plain HTTP).",
                type="bool",
                default="false",
                env="DASHBOARD_BIND",
            ),
        ),
    ),
)


def is_visible(field: Field, values: dict) -> bool:
    """Return True when a field's ``show_if`` condition is met (or absent)."""
    if not field.show_if:
        return True
    dep_key, expected = field.show_if
    actual = values.get(dep_key, "")
    if isinstance(expected, (tuple, list, set)):
        return actual in expected
    return actual == expected


def iter_fields() -> list[Field]:
    return [f for s in SECTIONS for f in s.fields]


def field_by_key(key: str) -> Field | None:
    for s in SECTIONS:
        for f in s.fields:
            if f.key == key:
                return f
    return None


def as_json() -> dict:
    """Serializable view of the schema for the browser setup wizard."""
    return {
        "sections": [asdict(s) for s in SECTIONS],
        "mail_provider_presets": MAIL_PROVIDER_PRESETS,
    }
