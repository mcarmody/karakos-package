"""bin/login-ask.py: the "password needed" notice on the package's asks. Discord REST is stubbed."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARKER = "logins-fixture-7f3a"


@pytest.fixture
def login_ask(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("OWNER_DISCORD_ID", "1001")
    monkeypatch.setenv("DASHBOARD_USER", "alex")
    monkeypatch.setenv("DASHBOARD_USERS", f"sam:{MARKER}")
    for name in ("DASHBOARD_PUBLIC_URL", "ASK_EXTRA_OWNER_IDS", "KARAKOS_AGENT", "KARAKOS_SHARD"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channels.json").write_text(json.dumps({"channels": {"general": {"id": "555"}}}))
    spec = importlib.util.spec_from_file_location("login_ask_mod", ROOT / "bin" / "login-ask.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.calls = []

    def fake_discord(method, path, body=None):
        m.calls.append((method, path, body))
        return 200, {"id": "900"}

    monkeypatch.setattr(m.ask, "discord", fake_discord)
    monkeypatch.setattr(m.ask.time, "sleep", lambda s: None)
    return m


def post_args(**over):
    args = {"state": "no_login", "site-key": "club-example", "site-name": "Example Club",
            "sign-in-url": "https://club.example.invalid/login", "for": "alex", "errand-id": "e1",
            "errand-title": "Membership renewal", "requester": "main"}
    args.update({k.replace("_", "-"): v for k, v in over.items()})
    return ["post"] + [part for k, v in args.items() for part in (f"--{k}", v)]


def stored(m, ask_id):
    return json.loads((m.ask.ask_dir() / f"{ask_id}.json").read_text())


def run(m, capsys, argv):
    code = m.main(argv)
    return code, capsys.readouterr()


def test_login_ask_posts_one_ask_with_its_login_block(login_ask, capsys):
    code, out = run(login_ask, capsys, post_args())
    assert code == 0
    ask = stored(login_ask, out.out.strip())
    assert ask["status"] == "pending"
    assert ask["title"] == "Example Club needs a password"
    assert ask["on_answer"] == {"type": "poke", "agent": "main"}
    assert ask["mention_owner"] is True
    assert ask["footer"] == "For Alex"
    assert ask["login"] == {
        "state": "no_login", "site_key": "club-example", "site_name": "Example Club",
        "sign_in_url": "https://club.example.invalid/login", "account": "", "for_principal": "alex",
        "errand_id": "e1", "errand_title": "Membership renewal", "login_id": "", "site_message": "",
        "errands": ["e1"]}
    assert MARKER not in json.dumps(ask) + json.dumps(login_ask.calls) + out.out + out.err


def test_login_ask_without_a_dashboard_address_has_no_link_buttons(login_ask, capsys):
    _, out = run(login_ask, capsys, post_args())
    ask = stored(login_ask, out.out.strip())
    assert [o["label"] for o in ask["options"]] == ["It's saved, try again", "Skip this errand"]
    assert not any(o.get("url") for o in ask["options"])
    assert "under Logins in the dashboard" in ask["problem"]


def test_login_ask_links_to_the_dashboard_when_it_has_an_https_address(login_ask, capsys, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "https://dashboard.example.com/")
    _, out = run(login_ask, capsys, post_args())
    ask_id = out.out.strip()
    assert stored(login_ask, ask_id)["options"][0]["url"] == f"https://dashboard.example.com/logins/save/{ask_id}"
    login_id = "a" * 24
    _, out = run(login_ask, capsys, post_args(state="rejected", site_key="shop-example", login_id=login_id))
    second = out.out.strip()
    urls = [o.get("url") for o in stored(login_ask, second)["options"]]
    assert urls == [f"https://dashboard.example.com/logins/{login_id}?ask={second}"] * 2


def test_login_ask_locked_links_only_an_https_sign_in_page(login_ask, capsys):
    _, out = run(login_ask, capsys, post_args(state="locked"))
    assert stored(login_ask, out.out.strip())["options"][0]["url"] == "https://club.example.invalid/login"
    _, out = run(login_ask, capsys, post_args(state="locked", site_key="plain", sign_in_url="http://plain.invalid"))
    assert not any(o.get("url") for o in stored(login_ask, out.out.strip())["options"])


def test_login_ask_a_second_errand_joins_the_open_ask(login_ask, capsys):
    _, first = run(login_ask, capsys, post_args())
    posts = sum(1 for c in login_ask.calls if c[0] == "POST")
    _, second = run(login_ask, capsys, post_args(errand_id="e2", **{"for": "both"}))
    assert second.out == first.out
    ask = stored(login_ask, first.out.strip())
    assert ask["login"]["errands"] == ["e1", "e2"]
    assert ask["problem"].endswith("2 errands are waiting.")
    assert ask["embed"]["description"] == ask["problem"]
    assert sum(1 for c in login_ask.calls if c[0] == "POST") == posts
    assert login_ask.calls[-1][0] == "PATCH"


def test_login_ask_for_both_names_the_accounts(login_ask, capsys):
    _, out = run(login_ask, capsys, post_args(**{"for": "both"}))
    ask = stored(login_ask, out.out.strip())
    assert ask["footer"] == "For Alex and Sam"
    assert ask["login"]["for_principal"] == "both"


def test_login_ask_refuses_an_unknown_account_and_channel(login_ask, capsys):
    code, out = run(login_ask, capsys, post_args(**{"for": "guest"}))
    assert code == 2 and "dashboard account" in out.err
    code, out = run(login_ask, capsys, post_args(channel="nowhere"))
    assert code == 1 and "unknown channel" in out.err
    assert login_ask.ask.all_asks() == []
    assert MARKER not in out.out + out.err


def test_login_ask_resolve_closes_the_open_ask(login_ask, capsys):
    _, out = run(login_ask, capsys, post_args())
    ask_id = out.out.strip()
    code, _ = run(login_ask, capsys, ["resolve", "--site-key", "club-example", "--note", "Signed in"])
    assert code == 0
    assert (stored(login_ask, ask_id)["status"], stored(login_ask, ask_id)["note"]) == ("resolved", "Signed in")
    code, _ = run(login_ask, capsys, ["resolve", "--site-key", "club-example", "--note", "again"])
    assert code == 0
    # A closed ask is not joined: the next errand posts a new one.
    _, out = run(login_ask, capsys, post_args(errand_id="e9"))
    assert out.out.strip() != ask_id
