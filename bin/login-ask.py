#!/usr/bin/env python3
"""login-ask.py - the "password needed" notice as an ask (docs/SECRETS.md, "Website logins").

When an errand hits a login state a person can fix, the agent runs this instead of writing a sentence:

    login-ask.py post --state no_login|rejected|locked --site-key K --site-name N --sign-in-url U
                      --for <account>|both --errand-id E --errand-title T [--account A] [--login-id L]
                      [--site-message M] [--channel C] --requester <agent>
        Posts one ask (bin/ask.py). The dashboard lists it under Logins. Prints the ask id. One open ask
        per site key: a second errand for a site that already has one joins it ("<n> errands are waiting").
    login-ask.py resolve --site-key K --note T
        Resolves the open login ask for K, if any. Exit 0 either way.

The ask's on_answer pokes the requester, so the agent that asked learns the answer. With
DASHBOARD_PUBLIC_URL set to the dashboard's https address, the buttons link to its Logins pages.
No password is ever an argument of this script.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATES = ("no_login", "rejected", "locked")


def _ask_module():
    spec = importlib.util.spec_from_file_location("ask_for_login", HERE / "ask.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ask = _ask_module()


def accounts() -> list[str]:
    """The dashboard's account names, as the sign-in route reads them. Names only."""
    names = [(ask._env("DASHBOARD_USER") or "admin").strip().lower()]
    for pair in ask._env("DASHBOARD_USERS").split(","):
        name, sep, password = pair.strip().partition(":")
        if sep and password:
            names.append(name.strip().lower())
    return list(dict.fromkeys(n for n in names if n))


def dashboard_logins_url() -> str:
    """The Logins address for link buttons, or "" when the dashboard has no https address set."""
    base = ask._env("DASHBOARD_PUBLIC_URL").strip().rstrip("/")
    return f"{base}/logins" if ask.URL_OPTION.fullmatch(base) else ""


def for_label(who: str) -> str:
    if who != "both":
        return who.capitalize()
    names = [n.capitalize() for n in accounts()]
    return " and ".join(names) if len(names) == 2 else "everyone"


def copy_for(state: str, site: str, errand_title: str, site_message: str) -> tuple[str, str]:
    if state == "no_login":
        return (f"{site} needs a password",
                f"The agent is working on: {errand_title}. Save the login once and it carries on.")
    if state == "rejected":
        problem = (f'{site} said "{site_message}". Update it to carry on.' if site_message.strip()
                   else "Update it to carry on.")
        return f"{site} rejected the password", problem
    return f"{site} locked the account", "Unlock it on their site, then tap Try again."


def options_for(state: str, site: str, sign_in_url: str, login_id: str) -> tuple[list[dict], int]:
    """(options, recommended index). A url option is a link and never an answer; without the
    dashboard's address every button is an answer, so none claims to open a page."""
    hub = dashboard_logins_url()
    if state == "no_login":
        if hub:
            return [{"label": "Add password", "url": f"{hub}/save/{{ask_id}}"}, {"label": "Skip this errand"}], 0
        return [{"label": "It's saved, try again"}, {"label": "Skip this errand"}], 0
    # `post` swaps {ask_id} for the new ask's id; the page then resolves the ask when it unpauses the login.
    detail = f"{hub}/{login_id}?ask={{ask_id}}" if hub and login_id else ""
    if state == "rejected":
        if detail:
            return [{"label": "Update", "url": detail}, {"label": "It's right, try again", "url": detail}], 0
        if hub:
            return [{"label": "Update", "url": hub}, {"label": "It's right, try again"}], 0
        return [{"label": "It's right, try again"}, {"label": "Skip this errand"}], 0
    site_link = ({"label": f"Open {site}", "url": sign_in_url} if ask.URL_OPTION.fullmatch(sign_in_url) else None)
    again = {"label": "Try again", "url": detail} if detail else {"label": "Try again"}
    if site_link:
        return [site_link, again], 0
    return [again, {"label": "Skip this errand"}], 0


def login_block(a: argparse.Namespace) -> dict:
    """What the dashboard reads off the ask file (dashboard/lib/logins/asks.ts)."""
    return {"state": a.state, "site_key": a.site_key, "site_name": a.site_name,
            "sign_in_url": a.sign_in_url, "account": a.account, "for_principal": a.for_principal,
            "errand_id": a.errand_id, "errand_title": a.errand_title, "login_id": a.login_id,
            "site_message": a.site_message, "errands": [a.errand_id]}


def build_spec(a: argparse.Namespace) -> dict:
    title, problem = copy_for(a.state, a.site_name, a.errand_title, a.site_message)
    options, recommended = options_for(a.state, a.site_name, a.sign_in_url, a.login_id)
    if not dashboard_logins_url():
        problem += " The login is under Logins in the dashboard."
    return {
        "channel": a.channel,
        "title": title,
        "problem": problem,
        "options": options,
        "recommendation": recommended,
        "mention_owner": True,
        "on_answer": {"type": "poke", "agent": a.requester},
        "footer": f"For {for_label(a.for_principal)}",
    }


def post_login_ask(a: argparse.Namespace) -> str:
    """Post through bin/ask.py, then stamp the login block on the stored ask. Returns its id."""
    posted = ask.post(build_spec(a))
    with ask.locked(posted["id"]):
        stored = ask.load(posted["id"])
        stored["login"] = login_block(a)
        ask.save(stored)
    return posted["id"]


def open_login_ask(site_key: str) -> dict | None:
    """The pending ask whose login.site_key is `site_key`. One per site key, never per account."""
    for stored in ask.all_asks():
        login = stored.get("login")
        if stored.get("status") == "pending" and isinstance(login, dict) and login.get("site_key") == site_key:
            return stored
    return None


@contextlib.contextmanager
def _post_lock():
    """One errand at a time through read, join and post: two errands at once make one ask. The engine's
    lock is per ask, and a new ask has no id yet, so this file lock stands in for it."""
    d = ask.ask_dir()
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "login-ask.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def join_errand(ask_id: str, errand_id: str) -> int:
    """Add the errand to the open ask and say "<n> errands are waiting". Returns n, or 0 when the ask was
    answered or closed before the lock came (the caller then posts a new one). No new message."""
    with ask.locked(ask_id):          # the lock an answer takes, so a join never races a button press
        stored = ask.load(ask_id)
        if stored.get("status") != "pending":
            return 0
        login = stored["login"]
        errands = list(login.get("errands") or [login.get("errand_id")])
        if errand_id not in errands:
            errands.append(errand_id)
        login["errands"] = errands
        n = len(errands)
        _, base = copy_for(login["state"], login["site_name"], login.get("errand_title", ""),
                           login.get("site_message", ""))
        stored["problem"] = f"{base} {n} errands are waiting."
        if isinstance(stored.get("embed"), dict):
            stored["embed"]["description"] = stored["problem"]
        ask.save(stored)
    try:
        ask.edit_open(stored)
    except Exception as e:  # noqa: BLE001 - the saved ask is the record; the embed edit is cosmetic
        print(f"login-ask: embed edit failed: {type(e).__name__}", file=sys.stderr)
    return n


def cmd_post(a: argparse.Namespace) -> int:
    a.for_principal = a.for_principal.strip().lower()
    if a.for_principal != "both" and a.for_principal not in accounts():
        print(f"login-ask: --for must be both or a dashboard account: {', '.join(accounts())}", file=sys.stderr)
        return 2
    try:
        with _post_lock():
            existing = open_login_ask(a.site_key)
            if existing and join_errand(existing["id"], a.errand_id):
                print(existing["id"])
                return 0
            print(post_login_ask(a))
            return 0
    except ask.SpecError as e:
        print(f"login-ask: {e}", file=sys.stderr)
        return 2
    except (ask.AskError, OSError, ValueError) as e:
        print(f"login-ask: {e}", file=sys.stderr)
        return 1


def cmd_resolve(a: argparse.Namespace) -> int:
    stored = open_login_ask(a.site_key)
    if stored:
        try:
            ask.close(stored["id"], "resolved", a.note)
        except ask.AskError as e:      # answered or closed meanwhile: nothing left to resolve
            print(f"login-ask: {e}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="login-ask.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post")
    p.add_argument("--state", required=True, choices=STATES)
    p.add_argument("--site-key", required=True)
    p.add_argument("--site-name", required=True)
    p.add_argument("--sign-in-url", required=True)
    p.add_argument("--for", dest="for_principal", required=True, help="a dashboard account, or both")
    p.add_argument("--errand-id", required=True)
    p.add_argument("--errand-title", required=True)
    p.add_argument("--account", default="")
    p.add_argument("--login-id", default="")
    p.add_argument("--site-message", default="")
    p.add_argument("--channel", default="general", help="a channel name from config/channels.json, or its id")
    p.add_argument("--requester", required=True)
    r = sub.add_parser("resolve")
    r.add_argument("--site-key", required=True)
    r.add_argument("--note", required=True)
    a = ap.parse_args(argv)
    return cmd_post(a) if a.cmd == "post" else cmd_resolve(a)


if __name__ == "__main__":
    sys.exit(main())
