"""Unattended setup: lib/setup_answers.py parser and validation, and the wiring
in setup.sh / install.sh / install.ps1. No Docker, no network."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import settings_schema as schema  # noqa: E402
import setup_answers as sa  # noqa: E402

GOOD = {
    "system_name": "Hearth", "owner_name": "Alex",
    "discord_bot_token": "tok", "discord_bot_id": "1000000000000001",
    "discord_server_id": "1000000000000002", "channel_general": "1000000000000003",
    "channel_signals": "1000000000000004", "owner_discord_id": "1000000000000005",
}


def write(tmp_path, data):
    p = tmp_path / "answers.json"
    p.write_text(json.dumps(data))
    return p


def test_minimal_file_gets_wizard_defaults(tmp_path):
    a, errs = sa.load(write(tmp_path, GOOD), env={})
    assert errs == []
    assert a["primary_agent_name"] == "Hearth"       # defaults to the system name
    assert a["monitor_agent_name"] == "monitor"
    assert (a["cost_daily_limit"], a["cost_monthly_limit"]) == ("25.00", "500.00")
    assert a["channel_staff"] == ""
    assert a["primary_model"] == "sonnet"
    assert a["monitor_model"] == "haiku"
    assert a["mail_provider"] == "none"
    assert a["calendar_mode"] == "none"
    assert a["dashboard_port"] == "3000"
    assert a["agent_server_port"] == "18791"
    assert a["dashboard_lan"] == "false"
    assert set(a) == set(sa.FIELDS)


def test_missing_required_fields_are_all_listed(tmp_path):
    a, errs = sa.load(write(tmp_path, {"system_name": "x"}), env={})
    assert a == {}
    for f in ("owner_name", "discord_bot_token", "discord_bot_id", "discord_server_id",
              "channel_general", "channel_signals", "owner_discord_id"):
        assert any(f"'{f}'" in e for e in errs), f
    assert not any("'system_name'" in e for e in errs)


def test_secret_from_env_var(tmp_path):
    data = {k: v for k, v in GOOD.items() if k != "discord_bot_token"}
    data["discord_bot_token_env"] = "MY_BOT"
    a, errs = sa.load(write(tmp_path, data), env={"MY_BOT": "s3cret"})
    assert errs == [] and a["discord_bot_token"] == "s3cret"


def test_unset_env_var_is_an_error_naming_the_variable(tmp_path):
    data = {k: v for k, v in GOOD.items() if k != "discord_bot_token"}
    data["discord_bot_token_env"] = "MY_BOT"
    _, errs = sa.load(write(tmp_path, data), env={})
    assert any("MY_BOT" in e and "not set" in e for e in errs)


def test_literal_wins_over_env_reference(tmp_path):
    data = dict(GOOD, discord_bot_token_env="MY_BOT")
    a, errs = sa.load(write(tmp_path, data), env={"MY_BOT": "other"})
    assert errs == [] and a["discord_bot_token"] == "tok"


def test_bad_env_var_name_rejected(tmp_path):
    data = dict(GOOD, claude_oauth_token_env="not a name; rm")
    _, errs = sa.load(write(tmp_path, data), env={})
    assert any("environment variable name" in e for e in errs)


def test_unknown_key_is_an_error_but_underscore_keys_are_comments(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, sytem_name="typo")), env={})
    assert any("unknown field 'sytem_name'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, _comment="hi")), env={})
    assert errs == []


@pytest.mark.parametrize("field", sa.SNOWFLAKES[:1] + ("owner_discord_id", "channel_general"))
def test_discord_ids_must_be_numeric(tmp_path, field):
    _, errs = sa.load(write(tmp_path, dict(GOOD, **{field: "not-an-id"})), env={})
    assert any(f"'{field}'" in e for e in errs)


def test_numbers_accepted_as_json_numbers(tmp_path):
    a, errs = sa.load(write(tmp_path, dict(GOOD, cost_daily_limit=10, cost_monthly_limit=100.5)), env={})
    assert errs == [] and a["cost_daily_limit"] == "10"


@pytest.mark.parametrize("daily,monthly", [("0", "500"), ("abc", "500"), ("-1", "500"), ("600", "500")])
def test_cost_limits_validated(tmp_path, daily, monthly):
    _, errs = sa.load(write(tmp_path, dict(GOOD, cost_daily_limit=daily, cost_monthly_limit=monthly)), env={})
    assert errs


def test_newline_in_value_rejected_because_it_lands_in_dot_env(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, owner_name="Alex\nEVIL=1")), env={})
    assert any("control character" in e for e in errs)


@pytest.mark.parametrize("monitor", ["relay", "Scheduler", "mcp-tools", "server", "Hearth"])
def test_monitor_name_rules_match_the_wizard(tmp_path, monitor):
    _, errs = sa.load(write(tmp_path, dict(GOOD, monitor_agent_name=monitor)), env={})
    assert any("monitor_agent_name" in e for e in errs)


def test_monitor_colliding_with_explicit_primary(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, primary_agent_name="Watcher", monitor_agent_name="watcher")), env={})
    assert errs


def test_unreadable_and_non_object_files(tmp_path):
    assert sa.load(tmp_path / "nope.json", env={})[1]
    p = tmp_path / "x.json"
    p.write_text("{not json")
    assert "cannot read" in sa.load(p, env={})[1][0]
    p.write_text("[]")
    assert "JSON object" in sa.load(p, env={})[1][0]


def test_cli_prints_json_on_success_and_problem_list_on_failure(tmp_path):
    ok = subprocess.run([sys.executable, str(ROOT / "lib/setup_answers.py"), str(write(tmp_path, GOOD))],
                        capture_output=True, text=True)
    assert ok.returncode == 0 and json.loads(ok.stdout)["system_name"] == "Hearth"
    bad = subprocess.run([sys.executable, str(ROOT / "lib/setup_answers.py"),
                          str(write(tmp_path, {}))], capture_output=True, text=True)
    assert bad.returncode == 2 and "missing required field 'system_name'" in bad.stderr
    assert bad.stdout == ""


def test_example_file_parses_once_its_env_var_is_set():
    a, errs = sa.load(ROOT / "docs/answers.example.json", env={"KARAKOS_DISCORD_BOT_TOKEN": "t"})
    assert errs == [], errs
    assert set(a) == set(sa.FIELDS)


def test_fields_derived_from_schema():
    schema_keys = [f.key for f in schema.iter_all_fields()]
    assert list(sa.FIELDS) == schema_keys
    assert "calendar_links" in sa.SECRET_FIELDS
    assert "discord_bot_token" in sa.SECRET_FIELDS
    assert "mail_password" in sa.SECRET_FIELDS
    assert "ha_token" in sa.SECRET_FIELDS
    assert "github_token" in sa.SECRET_FIELDS
    assert "notify_url" in sa.SECRET_FIELDS
    assert "owner_discord_id" in sa.SNOWFLAKES
    assert sa.MONEY == ("cost_daily_limit", "cost_monthly_limit")


def test_every_wizard_field_is_in_the_answers_schema():
    """Every interactive setup.sh save_state key exists in the schema."""
    keys = set(re.findall(r"save_state (\w+) ", (ROOT / "setup.sh").read_text()))
    assert keys <= set(sa.FIELDS), keys - set(sa.FIELDS)


# ---- typed and conditional validation -------------------------------------

@pytest.mark.parametrize("extra,field,bad", [
    ({}, "primary_model", "gpt-4"),
    ({}, "monitor_model", "invalid"),
    ({}, "mail_provider", "outlook"),
    ({"mail_provider": "gmail", "mail_address": "user@example.com", "mail_password": "pw"}, "mail_mode", "delete"),
    ({}, "calendar_mode", "exchange"),
])
def test_choice_validation(tmp_path, extra, field, bad):
    _, errs = sa.load(write(tmp_path, dict(GOOD, **extra, **{field: bad})), env={})
    assert any(f"'{field}'" in e for e in errs)


def test_bool_accepts_strings_and_json_booleans(tmp_path):
    a, errs = sa.load(write(tmp_path, dict(GOOD, builder_enabled=True, reviewer_enabled="false")), env={})
    assert errs == []
    assert a["builder_enabled"] == "true"
    assert a["reviewer_enabled"] == "false"
    _, errs = sa.load(write(tmp_path, dict(GOOD, builder_enabled="yes")), env={})
    assert any("'builder_enabled'" in e for e in errs)


@pytest.mark.parametrize("field,bad", [
    ("dashboard_port", "0"),
    ("dashboard_port", "70000"),
    ("dashboard_port", "abc"),
    ("agent_server_port", "65536"),
    ("max_concurrent_builders", "0"),
    ("message_retention_days", "-5"),
])
def test_int_and_port_validation(tmp_path, field, bad):
    _, errs = sa.load(write(tmp_path, dict(GOOD, **{field: bad})), env={})
    assert any(f"'{field}'" in e for e in errs)


def test_timezone_and_fraction_validation(tmp_path):
    a, errs = sa.load(write(tmp_path, dict(GOOD, timezone="America/Los_Angeles", cost_warning_threshold="0.8")), env={})
    assert errs == [] and a["timezone"] == "America/Los_Angeles"
    _, errs = sa.load(write(tmp_path, dict(GOOD, timezone="Mars/Olympus")), env={})
    assert any("'timezone'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, cost_warning_threshold="1.5")), env={})
    assert any("'cost_warning_threshold'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, cost_warning_threshold="-0.1")), env={})
    assert any("'cost_warning_threshold'" in e for e in errs)


def test_mail_conditional_rules(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, mail_provider="gmail")), env={})
    assert any("'mail_address'" in e for e in errs)
    assert any("'mail_password'" in e for e in errs)

    _, errs = sa.load(write(tmp_path, dict(GOOD, mail_provider="gmail", mail_address="not-an-email", mail_password="pw")), env={})
    assert any("'mail_address'" in e for e in errs)

    a, errs = sa.load(write(tmp_path, dict(GOOD, mail_provider="gmail", mail_address="user@example.com", mail_password="pw")), env={})
    assert errs == [] and a["mail_provider"] == "gmail"

    _, errs = sa.load(write(tmp_path, dict(GOOD, mail_provider="other", mail_address="user@example.com", mail_password="pw")), env={})
    assert any("'mail_imap_host'" in e for e in errs)
    assert any("'mail_smtp_host'" in e for e in errs)

    a, errs = sa.load(write(tmp_path, dict(
        GOOD, mail_provider="other", mail_address="user@example.com", mail_password="pw",
        mail_imap_host="imap.example.com", mail_smtp_host="smtp.example.com",
        mail_imap_port="993", mail_smtp_port="587",
    )), env={})
    assert errs == []


def test_hidden_fields_not_validated(tmp_path):
    # mail_imap_port is hidden when mail_provider=none, so invalid value is ignored
    a, errs = sa.load(write(tmp_path, dict(GOOD, mail_provider="none", mail_imap_port="99999")), env={})
    assert errs == []


def test_calendar_conditional_rules(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, calendar_mode="link")), env={})
    assert any("'calendar_links'" in e for e in errs)

    a, errs = sa.load(write(tmp_path, dict(
        GOOD, calendar_mode="link",
        calendar_links="https://example.com/a.ics\nhttps://example.com/b.ics",
    )), env={})
    assert errs == []

    _, errs = sa.load(write(tmp_path, dict(GOOD, calendar_mode="caldav", caldav_url="ftp://example.com")), env={})
    assert any("'caldav_url'" in e for e in errs)
    assert any("'caldav_user'" in e for e in errs)
    assert any("'caldav_password'" in e for e in errs)

    _, errs = sa.load(write(tmp_path, dict(GOOD, calendar_mode="google")), env={})
    assert any("'google_client_id'" in e for e in errs)
    assert any("'google_client_secret'" in e for e in errs)
    assert any("'google_refresh_token'" in e for e in errs)


def test_ha_url_and_token_go_together(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, ha_url="https://ha.example.com")), env={})
    assert any("'ha_token'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, ha_token="secret-tok")), env={})
    assert any("'ha_url'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, ha_url="not-a-url", ha_token="secret-tok")), env={})
    assert any("'ha_url'" in e for e in errs)
    a, errs = sa.load(write(tmp_path, dict(GOOD, ha_url="https://ha.example.com", ha_token="secret-tok")), env={})
    assert errs == [] and a["ha_url"] == "https://ha.example.com"


def test_multiline_pipe_and_control_char_rejected(tmp_path):
    _, errs = sa.load(write(tmp_path, dict(GOOD, github_repos="org/one\norg/two|bad")), env={})
    assert any("'|'" in e for e in errs)
    _, errs = sa.load(write(tmp_path, dict(GOOD, github_repos="org/one\r\norg/two")), env={})
    assert any("control character" in e for e in errs)
    a, errs = sa.load(write(tmp_path, dict(GOOD, github_repos="org/one\norg/two")), env={})
    assert errs == [] and a["github_repos"] == "org/one\norg/two"


def test_secret_value_not_leaked_in_errors(tmp_path):
    secret = "super-secret-value-123"
    _, errs = sa.load(write(tmp_path, dict(GOOD, ha_token=secret)), env={})
    assert errs and all(secret not in e for e in errs)


# ---- wiring ---------------------------------------------------------------

def test_setup_sh_accepts_answers_and_never_prompts_in_that_mode():
    s = (ROOT / "setup.sh").read_text()
    assert "--answers" in s and "KARAKOS_ANSWERS" in s
    for marker in ("Resume from previous setup", "Continue anyway?", "Ready to launch"):
        i = s.index(marker)
        assert "ANSWERS_FILE" in s[max(0, i - 200):i], f"prompt not gated: {marker}"
    r = subprocess.run(["bash", str(ROOT / "setup.sh"), "--answers"], capture_output=True, text=True)
    assert r.returncode == 2 and "needs a file" in r.stderr


def test_setup_sh_stamps_the_data_folder_before_anything_writes_into_it():
    text = (ROOT / "setup.sh").read_text()
    stamp = text.index('lib/migrate/guard.py" stamp --fresh "${SCRIPT_DIR}/data"')
    assert stamp < text.index("-m lib.graph init \"${SCRIPT_DIR}/data\"")
    assert stamp < text.index("lib/buildq.py\" init")
    # An agent is registered on its channels, so the channels come first.
    channels = text.index("jq '.' > \"$CHANNELS_CONFIG\"")
    agents = text.index("bin/create-agent.sh")
    assert stamp < channels < agents


def test_a_host_without_numpy_still_gets_a_stamped_data_folder(tmp_path):
    """Runs setup.sh's own stamp block with a python3 that has no numpy, as on a clean machine, then lets
    the build queue write its database. Unstamped, the native install refused to start (exit 78)."""
    text = (ROOT / "setup.sh").read_text()
    a = text.index("    # Fresh install only: ")
    block = text[a:text.index("    # Create channels.json", a)]
    shutil.copytree(ROOT / "lib", tmp_path / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "numpy.py").write_text("raise ModuleNotFoundError(\"No module named 'numpy'\")\n")
    (stubs / "python3").write_text(f"#!/bin/sh\nPYTHONPATH='{stubs}' exec '{sys.executable}' \"$@\"\n")
    (stubs / "python3").chmod(0o755)
    script = f"""set -euo pipefail
SCRIPT_DIR='{tmp_path}'
error() {{ echo "error: $*"; }}
warn() {{ echo "warn: $*"; }}
{block}
python3 "$SCRIPT_DIR/lib/buildq.py" init --db "$SCRIPT_DIR/data/build-queue.db"
python3 "$SCRIPT_DIR/lib/migrate/guard.py" check "$SCRIPT_DIR/data"
"""
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                       env={"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in r.stderr and "warn" not in r.stdout
    assert (tmp_path / "data" / "build-queue.db").exists()


def test_install_sh_pins_main_and_passes_answers_through():
    s = (ROOT / "install.sh").read_text()
    assert 'KARAKOS_BRANCH="${KARAKOS_BRANCH:-main}"' in s
    clones = re.findall(r"^\s*git clone .*$", s, re.M)
    assert clones and all('--branch "$KARAKOS_BRANCH"' in c for c in clones), clones
    assert "--answers" in s and "KARAKOS_ANSWERS" in s
    assert 'SETUP_ARGS+=(--answers "$ANSWERS_FILE")' in s
    assert './setup.sh ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"}' in s


def test_install_ps1_pins_main():
    s = (ROOT / "install.ps1").read_text()
    assert '"main"' in s and "KARAKOS_BRANCH" in s
    clones = re.findall(r"^\s*git clone .*$", s, re.M)
    assert clones and all("--branch $KarakosBranch" in c for c in clones), clones


def test_install_sh_rejects_missing_answers_file():
    r = subprocess.run(["bash", str(ROOT / "install.sh"), "--answers", "/nonexistent.json"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "answers file not found" in r.stderr


@pytest.mark.parametrize("sudo_works", [True, False])
def test_answers_mode_gets_pyyaml_before_it_reads_the_answers(tmp_path, sudo_works):
    """A host without PyYAML: reading the answers file needs it, so it is installed first. An account
    without sudo gets a message that says what to install, not a traceback."""
    shutil.copy(ROOT / "setup.sh", tmp_path / "setup.sh")
    shutil.copytree(ROOT / "lib", tmp_path / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    installed, stubs = tmp_path / "yaml-installed", tmp_path / "stubs"
    stubs.mkdir()

    def stub(name, body):
        (stubs / name).write_text("#!/bin/sh\n" + body)
        (stubs / name).chmod(0o755)
    stub("python3", f"""[ -e '{installed}' ] && exec '{sys.executable}' "$@"
case "$*" in *"import yaml"*|*setup_answers.py*) echo "ModuleNotFoundError: No module named 'yaml'" >&2; exit 1;; esac
exec '{sys.executable}' "$@"
""")
    stub("sudo", f"touch '{installed}'\n" if sudo_works else "echo 'sudo: a password is required' >&2; exit 1\n")
    stub("apt-get", "exit 0\n")
    stub("docker", "exit 1\n")  # setup stops here, right after the answers are read
    r = subprocess.run(["bash", str(tmp_path / "setup.sh"), "--answers", str(write(tmp_path, GOOD))],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                       env={"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(tmp_path), "TERM": "dumb"})
    out = r.stdout + r.stderr
    assert r.returncode == 1
    assert "ModuleNotFoundError" not in out
    assert ("Loaded answers from" in out) is sudo_works, out
    assert ("python3-yaml" in out and "administrator" in out) is not sudo_works, out
