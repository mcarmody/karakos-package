"""Tests for lib/settings_schema.py, lib/setup_env.py and registry model flags."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import native_launch  # noqa: E402
import registry  # noqa: E402
import settings_schema as schema  # noqa: E402
import setup_answers as sa  # noqa: E402
import setup_env  # noqa: E402

GOOD = {
    "system_name": "Hearth",
    "owner_name": "Alex",
    "discord_bot_token": "tok",
    "discord_bot_id": "1000000000000001",
    "discord_server_id": "1000000000000002",
    "channel_general": "1000000000000003",
    "channel_signals": "1000000000000004",
    "owner_discord_id": "1000000000000005",
}


def parse_systemd_env_file(text: str) -> dict[str, str]:
    """Minimal parser following systemd.exec(5) EnvironmentFile= quoting rules."""
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if "=" not in line:
            continue
        key, rest = line.split("=", 1)
        key = key.strip()
        out: list[str] = []
        state = "value"
        i = 0
        while i < len(rest):
            ch = rest[i]
            if state == "value":
                if ch == "'":
                    state = "single"
                elif ch == '"':
                    state = "double"
                elif ch == "\\":
                    if i + 1 < len(rest):
                        i += 1
                        out.append(rest[i])
                else:
                    out.append(ch)
            elif state == "single":
                if ch == "'":
                    state = "value"
                else:
                    out.append(ch)
            elif state == "double":
                if ch == '"':
                    state = "value"
                elif ch == "\\" and i + 1 < len(rest):
                    nxt = rest[i + 1]
                    if nxt in ('"', "\\", "$", "`"):
                        out.append(nxt)
                        i += 1
                    else:
                        out.append("\\")
                else:
                    out.append(ch)
            i += 1
        result[key] = "".join(out)
    return result


@pytest.mark.parametrize("value", [
    "simple",
    "hello world",
    "cost is $500",
    "not # a comment",
    'double "quoted" value',
    "single 'quoted' value",
    "leading'quote",
    "trailing'quote'",
    "double''quote",
    r"back\slash",
    r"mix 'all' $HOME #1 \"q\" \end",
    "it's",
    "a'b'c",
    "'",
    "x'$HOME",
    "q'`id`",
    r"b'\n",
    """d'"e""",
    "",
])
def test_quoting_parity_between_bash_and_systemd(tmp_path, value):
    env_file = tmp_path / "test.env"
    quoted = setup_env.quote_env_value(value)
    content = f"TEST_VAR={quoted}\n"
    env_file.write_text(content, encoding="utf-8")

    bash_res = subprocess.run(
        ["bash", "-c", f'set -a; . "{env_file}"; printf "%s" "$TEST_VAR"'],
        capture_output=True,
        text=True,
        check=True,
    )
    systemd_parsed = parse_systemd_env_file(content)
    native_parsed = native_launch.parse_env_text(content)

    assert bash_res.stdout == value
    assert systemd_parsed["TEST_VAR"] == value
    assert native_parsed["TEST_VAR"] == value


def test_quote_refuses_control_characters():
    with pytest.raises(ValueError, match="control character"):
        setup_env.quote_env_value("bad\nvalue")
    with pytest.raises(ValueError, match="control character"):
        setup_env.quote_env_value("bad\x00value")


def test_env_writer_replaces_existing_and_appends_groups(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# header\n"
        "AGENT_SERVER_TOKEN=keep_me\n"
        "TZ=UTC\n"
        "DASHBOARD_PORT=3000\n"
        "AGENT_SERVER_PORT=18791\n"
        "MAX_CONCURRENT_BUILDERS=1\n"
        "MAX_CONCURRENT_REVIEWERS=2\n"
        "MEMORY_DECAY_RATE=0.25\n"
        "MEMORY_MAX_EPISODES=15\n"
        "MESSAGE_RETENTION_DAYS=90\n",
        encoding="utf-8",
    )
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(json.dumps({
        **GOOD,
        "timezone": "America/Los_Angeles",
        "location": "Portland, OR",
        "dashboard_port": "3005",
        "agent_server_port": "18795",
        "dashboard_lan": "true",
        "max_concurrent_builders": "3",
        "max_concurrent_reviewers": "4",
        "memory_decay_rate": "0.15",
        "memory_max_episodes": "20",
        "message_retention_days": "120",
        "tool_audit_retention_days": "45",
        "cost_warning_threshold": "0.80",
        "mail_provider": "gmail",
        "mail_address": "user@example.com",
        "mail_password": "app $pw #1",
        "calendar_mode": "link",
        "calendar_links": "https://example.com/a.ics\nhttps://example.com/b.ics",
        "ha_url": "https://ha.example.com",
        "ha_token": "ha-tok",
        "notify_url": "https://ntfy.example.com/topic",
        "github_repos": "org/one\norg/two",
    }), encoding="utf-8")

    r = subprocess.run(
        [sys.executable, str(ROOT / "lib/setup_env.py"), str(answers_path), "--env", str(env_path)],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    mode = stat.S_IMODE(os.stat(env_path).st_mode)
    assert mode == 0o600

    text = env_path.read_text(encoding="utf-8")
    assert "AGENT_SERVER_TOKEN=keep_me" in text
    assert text.count("TZ=") == 1 and "TZ=America/Los_Angeles" in text
    assert text.count("DASHBOARD_PORT=") == 1 and "DASHBOARD_PORT=3005" in text
    assert text.count("AGENT_SERVER_PORT=") == 1 and "AGENT_SERVER_PORT=18795" in text
    assert text.count("MAX_CONCURRENT_BUILDERS=") == 1 and "MAX_CONCURRENT_BUILDERS=3" in text
    assert text.count("MAX_CONCURRENT_REVIEWERS=") == 1 and "MAX_CONCURRENT_REVIEWERS=4" in text
    assert text.count("MEMORY_DECAY_RATE=") == 1 and "MEMORY_DECAY_RATE=0.15" in text
    assert text.count("MEMORY_MAX_EPISODES=") == 1 and "MEMORY_MAX_EPISODES=20" in text
    assert text.count("MESSAGE_RETENTION_DAYS=") == 1 and "MESSAGE_RETENTION_DAYS=120" in text

    assert "# Mail\n" in text
    assert "# Calendar\n" in text
    assert "# Home Assistant\n" in text
    assert "# Alerts\n" in text
    assert "# GitHub\n" in text
    assert "# Network\n" in text

    parsed = parse_systemd_env_file(text)
    assert parsed["HOME_LOCATION"] == "Portland, OR"
    assert parsed["DASHBOARD_BIND"] == "0.0.0.0"
    assert parsed["MAIL_PASSWORD"] == "app $pw #1"
    assert parsed["CALENDAR_LINKS"] == "https://example.com/a.ics|https://example.com/b.ics"
    assert parsed["GITHUB_REPOS"] == "org/one|org/two"
    assert parsed["OUTAGE_ALERT_WEBHOOK_URL"] == "https://ntfy.example.com/topic"
    assert parsed["TOOL_AUDIT_RETENTION_DAYS"] == "45"
    assert parsed["COST_WARNING_THRESHOLD"] == "0.80"


def test_schema_sections_and_links():
    ids = [s.id for s in schema.SECTIONS]
    assert ids == [
        "basics", "claude", "discord", "agents", "limits",
        "mail", "calendar", "home_assistant", "alerts", "github",
        "memory", "network",
    ]
    data = schema.as_json()
    serialized = json.dumps(data)
    for url in (
        "https://discord.com/developers/applications",
        "https://myaccount.google.com/apppasswords",
        "https://account.apple.com/",
        "https://app.fastmail.com/settings/security/tokens",
        "https://console.cloud.google.com/apis/credentials",
        "https://www.home-assistant.io/docs/authentication/",
    ):
        assert url in serialized, f"missing link {url}"
    assert "Outlook" in serialized and "not supported" in serialized


def test_registry_init_accepts_model_options(tmp_path):
    r = subprocess.run(
        [
            sys.executable,
            str(ROOT / "lib/registry.py"),
            "init",
            "--workspace", str(tmp_path),
            "--primary-id", "hearth",
            "--primary-name", "Hearth",
            "--monitor-id", "monitor",
            "--monitor-name", "monitor",
            "--primary-model", "opus",
            "--monitor-model", "sonnet",
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    (tmp_path / "config" / "channels.json").write_text(
        json.dumps({"channels": {"general": {"id": "1000000000000003"}}}),
        encoding="utf-8",
    )
    reg = registry.load_registry(tmp_path)
    assert reg.primary().get("model") == "opus"
    assert reg.monitor().get("model") == "sonnet"


def test_setup_sh_wires_setup_env_and_models():
    text = (ROOT / "setup.sh").read_text(encoding="utf-8")
    assert "lib/setup_env.py" in text
    assert "--primary-model" in text
    assert "--monitor-model" in text
    assert "builder_enabled" in text
    assert "reviewer_enabled" in text


def test_json_view_marks_every_value_that_is_never_shown_again():
    shown = {f["key"]: f["secret"] for s in schema.as_json()["sections"] for f in s["fields"]}
    assert {k for k, secret in shown.items() if secret} == sa.SECRET_FIELDS
    assert shown["calendar_links"] is True
