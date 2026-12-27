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
    type: str = "text"      # text secret snowflake money int bool choice url email timezone multiline chips agents
    required: bool = False
    default: str = ""
    env: str = ""           # variable in config/.env; "" when setup.sh places it elsewhere
    choices: tuple = ()     # ((value, label), ...)
    advanced: bool = False
    show_if: tuple = ()     # (key, value) or (key, (v1, v2))
    link: str = ""          # where the user gets this value
    sublabels: tuple = ()   # optional descriptions aligned with choices


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    intro: str
    fields: tuple
    optional: bool = False
    check: str = ""         # connector name for the "Test" button


FREE_TEXT_MAX = 2000

MODEL_CHOICES = (
    ("opus", "Opus: the most capable"),
    ("sonnet", "Sonnet: capable and quicker"),
    ("haiku", "Haiku: the quickest"),
)

VOICE_CHOICES = (
    ("plain", "Plain"),
    ("warm", "Warm"),
    ("dry", "Dry"),
    ("formal", "Formal"),
)

VOICE_SUBLABELS = (
    ("plain", "Short, no small talk"),
    ("warm", "Friendly, still brief"),
    ("dry", "Some wit, no fuss"),
    ("formal", "Polite and complete"),
)

VOICE_DESCRIPTIONS = {
    "plain": "Plain: short, no small talk.",
    "warm": "Warm: friendly, still brief.",
    "dry": "Dry: some wit, no fuss.",
    "formal": "Formal: polite and complete.",
}

CHANGE_RULE_CHOICES = (
    ("ask", "Ask me first"),
    ("go", "Go ahead, then tell me"),
)

HELP_TOPICS = (
    "Plans and calendar",
    "Mail",
    "Meals and shopping",
    "Home devices",
    "Research",
    "Money",
    "Code",
    "Learning",
    "Work",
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
        id="about",
        title="About you",
        intro="Only your name is needed. The more it knows, the less you have to explain later.",
        fields=(
            Field(
                key="owner_name",
                label="Your name",
                help="What it calls you.",
                type="text",
                required=True,
                env="OWNER_NAME",
            ),
            Field(
                key="location",
                label="Where you live",
                help="For weather, shops and opening hours. City and region are enough.",
                type="text",
                default="",
                env="HOME_LOCATION",
            ),
            Field(
                key="timezone",
                label="Time zone",
                help="Taken from this computer. Change it if it is wrong.",
                type="timezone",
                default="",
                env="TZ",
            ),
            Field(
                key="household_members",
                label="Who else is at home?",
                help="Names, and anything it should know: ages, allergies, pets.",
                type="multiline",
                default="",
                env="",
            ),
            Field(
                key="help_topics",
                label="What should it help with?",
                help="This says where to start. It is not a limit.",
                type="chips",
                default="",
                choices=tuple((t, t) for t in HELP_TOPICS),
                env="",
            ),
            Field(
                key="about_extra",
                label="Anything else?",
                help="",
                type="multiline",
                default="",
                env="",
            ),
        ),
    ),
    Section(
        id="assistant",
        title="Your assistant",
        intro="Its name, how it talks, and how much it does without asking.",
        fields=(
            Field(
                key="system_name",
                label="Name",
                help="Everyone at home uses this name.",
                type="text",
                required=True,
                env="SYSTEM_NAME",
            ),
            Field(
                key="assistant_voice",
                label="How should it talk?",
                help="",
                type="choice",
                default="warm",
                choices=VOICE_CHOICES,
                sublabels=VOICE_SUBLABELS,
                env="",
            ),
            Field(
                key="assistant_character",
                label="In your own words",
                help="Its character, words to avoid, languages.",
                type="multiline",
                default="",
                env="",
            ),
            Field(
                key="change_rule",
                label="Before it changes something for you",
                help="For example, before it moves an event or answers a mail.",
                type="choice",
                default="ask",
                choices=CHANGE_RULE_CHOICES,
                env="",
            ),
        ),
    ),
    Section(
        id="claude",
        title="Claude",
        intro="Karakos thinks with Claude, on your own plan.",
        fields=(
            Field(
                key="claude_oauth_token",
                label="Claude token",
                help="Made with the command: claude setup-token",
                type="secret",
                default="",
                env="CLAUDE_CODE_OAUTH_TOKEN",
            ),
            Field(
                key="primary_model",
                label="Model for your assistant",
                help="Model used for your main assistant.",
                type="choice",
                default="sonnet",
                choices=MODEL_CHOICES,
                advanced=True,
                env="",
            ),
            Field(
                key="monitor_model",
                label="Model for the monitor",
                help="The monitor does small, frequent checks.",
                type="choice",
                default="haiku",
                choices=MODEL_CHOICES,
                advanced=True,
                env="",
            ),
        ),
    ),
    Section(
        id="discord",
        title="Discord",
        intro="Discord is where you talk with your assistant.",
        check="discord",
        fields=(
            Field(
                key="discord_bot_token",
                label="Bot token",
                help="Bot token from the Discord developer portal.",
                type="secret",
                required=True,
                env="DISCORD_BOT_TOKEN_PRIMARY",
                link="https://discord.com/developers/applications",
            ),
            Field(
                key="discord_bot_id",
                label="Bot ID",
                help="Numeric user ID of your Discord bot (15 to 25 digits).",
                type="snowflake",
                required=True,
                env="DISCORD_BOT_ID_PRIMARY",
                link="https://discord.com/developers/applications",
            ),
            Field(
                key="discord_server_id",
                label="Server ID",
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
                label="Staff channel ID",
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
        title="More agents",
        intro="Two agents always run. Add others if you have a job for them, now or later.",
        optional=True,
        fields=(
            Field(
                key="builder_enabled",
                label="Builder",
                help="Writes and changes code when you ask for it.",
                type="bool",
                default="false",
                env="",
            ),
            Field(
                key="reviewer_enabled",
                label="Reviewer",
                help="Checks what the builder made.",
                type="bool",
                default="false",
                env="",
            ),
            Field(
                key="extra_agents",
                label="Extra agents",
                help="Add another agent with a name, a job, and a voice.",
                type="agents",
                default="",
                env="",
            ),
        ),
    ),
    Section(
        id="mail",
        title="Mail",
        intro="Let Karakos read your mail, and write if you allow it.",
        optional=True,
        check="mail",
        fields=(
            Field(
                key="mail_provider",
                label="Mail provider",
                help="Personal Outlook accounts are not supported yet.",
                type="choice",
                default="none",
                choices=(
                    ("none", "None"),
                    ("gmail", "Gmail"),
                    ("icloud", "iCloud"),
                    ("fastmail", "Fastmail"),
                    ("yahoo", "Yahoo"),
                    ("other", "Other"),
                ),
                env="MAIL_PROVIDER",
            ),
            Field(
                key="mail_address",
                label="Mail address",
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
                label="IMAP server",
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
                label="SMTP server",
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
                label="What Karakos may do",
                help="Control whether the assistant can only read, create drafts, or send mail.",
                type="choice",
                default="read",
                choices=(
                    ("read", "Read only"),
                    ("draft", "Read, and write drafts"),
                    ("send", "Read, write drafts and send"),
                ),
                show_if=("mail_provider", MAIL_PROVIDERS_ACTIVE),
                env="MAIL_MODE",
            ),
        ),
    ),
    Section(
        id="calendar",
        title="Calendar",
        intro="Let Karakos see what is planned.",
        optional=True,
        check="calendar",
        fields=(
            Field(
                key="calendar_mode",
                label="How to connect",
                help="How your assistant reads your calendar.",
                type="choice",
                default="none",
                choices=(
                    ("none", "None"),
                    ("link", "A private calendar link (easiest, read only)"),
                    ("google", "Sign in with Google"),
                    ("caldav", "CalDAV, for iCloud, Fastmail and others"),
                ),
                env="CALENDAR_MODE",
            ),
            Field(
                key="calendar_links",
                label="Private calendar addresses",
                help="One iCal address on each line. Anyone who has the address can read the calendar.",
                type="multiline",
                show_if=("calendar_mode", "link"),
                env="CALENDAR_LINKS",
            ),
            Field(
                key="google_client_id",
                label="Client ID",
                help="From Google Cloud console credentials page.",
                type="text",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CLIENT_ID",
                link="https://console.cloud.google.com/apis/credentials",
            ),
            Field(
                key="google_client_secret",
                label="Client secret",
                help="Client secret for your Google OAuth credentials.",
                type="secret",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CLIENT_SECRET",
            ),
            Field(
                key="google_refresh_token",
                label="Google sign-in",
                help="Filled automatically after signing in with Google.",
                type="secret",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_REFRESH_TOKEN",
            ),
            Field(
                key="google_calendar_id",
                label="Calendar ID",
                help="primary is your main calendar.",
                type="text",
                default="primary",
                show_if=("calendar_mode", "google"),
                env="GOOGLE_CALENDAR_ID",
            ),
            Field(
                key="caldav_url",
                label="CalDAV address",
                help="Full http or https address of your CalDAV server.",
                type="url",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_URL",
            ),
            Field(
                key="caldav_user",
                label="User name",
                help="Username for your CalDAV server.",
                type="text",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_USER",
            ),
            Field(
                key="caldav_password",
                label="Password",
                help="Password or app password for your CalDAV server.",
                type="secret",
                show_if=("calendar_mode", "caldav"),
                env="CALDAV_PASSWORD",
            ),
            Field(
                key="calendar_write",
                label="Add and remove events",
                help="Off: Karakos can only look.",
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
        intro="Let Karakos see your home, and switch things if you allow it.",
        optional=True,
        check="home_assistant",
        fields=(
            Field(
                key="ha_url",
                label="Home Assistant address",
                help="Base http or https URL of your Home Assistant instance.",
                type="url",
                default="",
                env="HA_URL",
            ),
            Field(
                key="ha_token",
                label="Access token",
                help="In Home Assistant, open your profile, then Security, then Long-lived access tokens.",
                type="secret",
                default="",
                env="HA_TOKEN",
                link="https://www.home-assistant.io/docs/authentication/",
            ),
            Field(
                key="ha_control",
                label="Switch devices",
                help="Off: Karakos can only look.",
                type="bool",
                default="false",
                env="HA_CONTROL",
            ),
        ),
    ),
    Section(
        id="alerts",
        title="Alerts",
        intro="A message on your phone when Karakos cannot reach Discord.",
        optional=True,
        check="notify",
        fields=(
            Field(
                key="notify_url",
                label="Alert address",
                help="An ntfy address, or a webhook that takes plain text.",
                type="secret",
                default="",
                env="OUTAGE_ALERT_WEBHOOK_URL",
            ),
            Field(
                key="outage_alert_after_s",
                label="Wait before the alert",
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
        intro="Let Karakos read your repositories.",
        optional=True,
        check="github",
        fields=(
            Field(
                key="github_token",
                label="Access token",
                help="Personal access token for GitHub API access.",
                type="secret",
                default="",
                env="GITHUB_TOKEN",
                link="https://github.com/settings/personal-access-tokens",
            ),
            Field(
                key="github_repos",
                label="Repositories",
                help="One on each line, as owner/name.",
                type="multiline",
                default="",
                env="GITHUB_REPOS",
            ),
        ),
    ),
    Section(
        id="limits",
        title="Spending limits",
        intro="The agents stop when they reach a limit.",
        optional=True,
        fields=(
            Field(
                key="cost_daily_limit",
                label="Daily limit",
                help="Stop starting new turns after this much spend in a day.",
                type="money",
                default="25.00",
                env="COST_DAILY_LIMIT",
            ),
            Field(
                key="cost_monthly_limit",
                label="Monthly limit",
                help="Stop starting new turns after this much spend in a month.",
                type="money",
                default="500.00",
                env="COST_MONTHLY_LIMIT",
            ),
            Field(
                key="cost_warning_threshold",
                label="Warn at this share of a limit",
                help="0.75 means 75 percent.",
                type="text",
                default="0.75",
                advanced=True,
                env="COST_WARNING_THRESHOLD",
            ),
            Field(
                key="max_concurrent_builders",
                label="Builders at the same time",
                help="Number of builder tasks allowed to run at the same time.",
                type="int",
                default="1",
                advanced=True,
                env="MAX_CONCURRENT_BUILDERS",
            ),
            Field(
                key="max_concurrent_reviewers",
                label="Reviewers at the same time",
                help="Number of reviewer tasks allowed to run at the same time.",
                type="int",
                default="2",
                advanced=True,
                env="MAX_CONCURRENT_REVIEWERS",
            ),
        ),
    ),
)

# Fields removed from the setup pages but still accepted in answers files and
# written to config/.env so existing installs and answer files keep working.
LEGACY_FIELDS: tuple[Field, ...] = (
    Field(
        key="primary_agent_name",
        label="Name of the main agent",
        help="Leave blank to use the system name.",
        type="text",
        default="",
        env="",
    ),
    Field(
        key="monitor_agent_name",
        label="Name of the monitor",
        help="Must differ from the primary agent and cannot be relay, scheduler, mcp-tools or server.",
        type="text",
        default="monitor",
        env="",
    ),
    Field(
        key="memory_max_episodes",
        label="Conversations remembered per day",
        help="The nightly pass keeps the fullest ones. 0 means no limit.",
        type="int",
        default="0",
        advanced=True,
        env="MEMORY_MAX_EPISODES",
    ),
    Field(
        key="memory_decay_rate",
        label="Forgetting rate",
        help="How fast old conversation notes move behind newer ones. 0 keeps their place. Nothing is deleted.",
        type="text",
        default="0.25",
        advanced=True,
        env="MEMORY_DECAY_RATE",
    ),
    Field(
        key="message_retention_days",
        label="Keep messages for",
        help="Days to keep stored message logs.",
        type="int",
        default="90",
        advanced=True,
        env="MESSAGE_RETENTION_DAYS",
    ),
    Field(
        key="tool_audit_retention_days",
        label="Keep the activity log for",
        help="Days to keep stored tool audit records.",
        type="int",
        default="30",
        advanced=True,
        env="TOOL_AUDIT_RETENTION_DAYS",
    ),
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
        label="Open the dashboard from other devices",
        help="Phones and computers on your home network can then reach it with the password.",
        type="bool",
        default="false",
        env="DASHBOARD_BIND",
    ),
)

LEGACY_FIELD_KEYS = frozenset(f.key for f in LEGACY_FIELDS)


def is_secret(field: Field) -> bool:
    """Never shown again once saved. A private calendar address lets anyone read."""
    return field.type == "secret" or field.key == "calendar_links"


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


def iter_all_fields() -> list[Field]:
    return [f for s in SECTIONS for f in s.fields] + list(LEGACY_FIELDS)


def field_by_key(key: str) -> Field | None:
    for s in SECTIONS:
        for f in s.fields:
            if f.key == key:
                return f
    for f in LEGACY_FIELDS:
        if f.key == key:
            return f
    return None


def as_json() -> dict:
    """Serializable view of the schema for the browser setup wizard."""
    return {
        "sections": [
            {**asdict(s), "fields": [{**asdict(f), "secret": is_secret(f)} for f in s.fields]}
            for s in SECTIONS
        ],
        "mail_provider_presets": MAIL_PROVIDER_PRESETS,
    }
