"""A stand-in for lib/settings_schema.py, for the mock server only.

The real page reads GET /api/schema, so the words here are not the product's.
"""
def f(key, label, type="text", help="", **kw):
    return {"key": key, "label": label, "help": help, "type": type, "required": False, "default": "", "env": "",
            "choices": [], "advanced": False, "show_if": [], "link": "", **kw}

MODELS = [["opus", "Opus: the most capable"], ["sonnet", "Sonnet: capable and quicker"], ["haiku", "Haiku: the quickest"]]
DISCORD = "https://discord.com/developers/applications"
SECTIONS = [
    {"id": "basics", "title": "Names and place", "intro": "What to call your assistant, and what it should call you.", "fields": [
        f("system_name", "Name for your assistant", help="People in your home will use this name.", required=True),
        f("owner_name", "Your name", required=True),
        f("timezone", "Time zone", "timezone", "Taken from this computer. Change it if it is wrong."),
        f("location", "City and region", help="For weather and local questions.")]},
    {"id": "claude", "title": "Claude", "intro": "Karakos thinks with Claude, on your own plan.", "check": "", "fields": [
        f("claude_oauth_token", "Claude token", "secret", "Made with the command: claude setup-token"),
        f("primary_model", "Model for your assistant", "choice", default="sonnet", choices=MODELS),
        f("monitor_model", "Model for the monitor", "choice", "The monitor does small, frequent checks.", default="haiku", choices=MODELS)]},
    {"id": "discord", "title": "Discord", "intro": "Discord is where you talk with your assistant.", "check": "discord", "fields": [
        f("discord_bot_token", "Bot token", "secret", required=True, link=DISCORD),
        f("discord_bot_id", "Bot ID", "snowflake", required=True), f("discord_server_id", "Server ID", "snowflake", required=True),
        f("channel_general", "General channel ID", "snowflake", required=True), f("channel_signals", "Signals channel ID", "snowflake", required=True),
        f("channel_staff", "Staff channel ID", "snowflake"), f("owner_discord_id", "Your Discord user ID", "snowflake", required=True)]},
    {"id": "agents", "title": "Agents", "intro": "Karakos starts with two agents. You can add two more.", "fields": [
        f("primary_agent_name", "Name of the main agent", help="Leave empty to use your assistant's name."),
        f("monitor_agent_name", "Name of the monitor", default="monitor"),
        f("builder_enabled", "Builder", "bool", "An agent that writes code when you ask for a change.", default="false"),
        f("reviewer_enabled", "Reviewer", "bool", "An agent that checks the builder's work.", default="false")]},
    {"id": "limits", "title": "Spending limits", "intro": "The agents stop when they reach a limit.", "fields": [
        f("cost_daily_limit", "Daily limit", "money", default="25.00"), f("cost_monthly_limit", "Monthly limit", "money", default="500.00"),
        f("cost_warning_threshold", "Warn at this share of a limit", help="0.75 means 75 percent.", default="0.75", advanced=True),
        f("max_concurrent_builders", "Builders at the same time", "int", default="1", advanced=True),
        f("max_concurrent_reviewers", "Reviewers at the same time", "int", default="2", advanced=True)]},
    {"id": "mail", "title": "Mail", "intro": "Let Karakos read your mail, and write if you allow it.", "optional": True, "check": "mail", "fields": [
        f("mail_provider", "Mail provider", "choice", "Personal Outlook accounts are not supported yet.", default="none",
          choices=[["none", "None"], ["gmail", "Gmail"], ["icloud", "iCloud"], ["fastmail", "Fastmail"], ["yahoo", "Yahoo"], ["other", "Other"]]),
        *[{**x, "show_if": ["mail_provider", ["gmail", "icloud", "fastmail", "yahoo", "other"]]} for x in (
            f("mail_address", "Mail address", "email"), f("mail_password", "App password", "secret", link="https://myaccount.google.com/apppasswords"))],
        *[{**x, "show_if": ["mail_provider", "other"]} for x in (
            f("mail_imap_host", "IMAP server"), f("mail_imap_port", "IMAP port", "int", default="993"),
            f("mail_smtp_host", "SMTP server"), f("mail_smtp_port", "SMTP port", "int", default="465"))],
        f("mail_mode", "What Karakos may do", "choice", default="read", show_if=["mail_provider", ["gmail", "icloud", "fastmail", "yahoo", "other"]],
          choices=[["read", "Read only"], ["draft", "Read, and write drafts"], ["send", "Read, write drafts and send"]])]},
    {"id": "calendar", "title": "Calendar", "intro": "Let Karakos see what is planned.", "optional": True, "check": "calendar", "fields": [
        f("calendar_mode", "How to connect", "choice", default="none", choices=[["none", "None"], ["link", "A private calendar link (easiest, read only)"],
          ["google", "Sign in with Google"], ["caldav", "CalDAV, for iCloud, Fastmail and others"]]),
        f("calendar_links", "Private calendar addresses", "multiline", "One iCal address on each line. Anyone who has the address can read the calendar.", secret=True, show_if=["calendar_mode", "link"]),
        f("google_client_id", "Client ID", show_if=["calendar_mode", "google"]), f("google_client_secret", "Client secret", "secret", show_if=["calendar_mode", "google"]),
        f("google_refresh_token", "Google sign-in", "secret", show_if=["calendar_mode", "google"]),
        f("google_calendar_id", "Calendar ID", help="primary is your main calendar.", default="primary", show_if=["calendar_mode", "google"]),
        f("caldav_url", "CalDAV address", "url", show_if=["calendar_mode", "caldav"]), f("caldav_user", "User name", show_if=["calendar_mode", "caldav"]),
        f("caldav_password", "Password", "secret", show_if=["calendar_mode", "caldav"]),
        f("calendar_write", "Add and remove events", "bool", "Off: Karakos can only look.", default="false", show_if=["calendar_mode", ["google", "caldav"]])]},
    {"id": "home_assistant", "title": "Home Assistant", "intro": "Let Karakos see your home, and switch things if you allow it.", "optional": True, "check": "home_assistant", "fields": [
        f("ha_url", "Home Assistant address", "url"), f("ha_token", "Access token", "secret", "In Home Assistant, open your profile, then Security, then Long-lived access tokens.", link="https://www.home-assistant.io/docs/authentication/"),
        f("ha_control", "Switch devices", "bool", "Off: Karakos can only look.", default="false")]},
    {"id": "alerts", "title": "Alerts", "intro": "A message on your phone when Karakos cannot reach Discord.", "optional": True, "check": "notify", "fields": [
        f("notify_url", "Alert address", "secret", "An ntfy, Gotify or webhook address."), f("outage_alert_after_s", "Wait before the alert", "int", default="300", advanced=True)]},
    {"id": "github", "title": "GitHub", "intro": "Let Karakos read your repositories.", "optional": True, "check": "github", "fields": [
        f("github_token", "Access token", "secret", link="https://github.com/settings/personal-access-tokens"), f("github_repos", "Repositories", "multiline", "One on each line, as owner/name.")]},
    {"id": "memory", "title": "Memory", "intro": "The standard values suit most homes.", "optional": True, "check": "", "fields": [
        f("memory_max_episodes", "Conversations remembered per day", "int", help="0 means no limit.", default="0", advanced=True), f("memory_decay_rate", "Forgetting rate", help="0 never forgets. 1 forgets quickly.", default="0.25", advanced=True),
        f("message_retention_days", "Keep messages for", "int", default="90", advanced=True), f("tool_audit_retention_days", "Keep the activity log for", "int", default="30", advanced=True)]},
    {"id": "network", "title": "Network", "intro": "Where the dashboard answers.", "optional": True, "check": "", "fields": [
        f("dashboard_port", "Dashboard port", "int", default="3000"), f("agent_server_port", "Agent server port", "int", default="18791", advanced=True),
        f("dashboard_lan", "Open the dashboard from other devices", "bool", "Phones and computers on your home network can then reach it with the password.", default="false")]},
]
for s in SECTIONS:
    s.setdefault("optional", False); s.setdefault("check", "")
