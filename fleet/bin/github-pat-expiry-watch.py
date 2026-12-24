#!/usr/bin/env python3
"""github-pat-expiry-watch.py — daily watch on the classic GitHub token's expiry date.

Why: the classic GitHub token expires on a fixed date and nothing watched it.
GitHub states the expiry in the response header
"Github-Authentication-Token-Expiration" on every API call made with that token, so one cheap call
tells us the date.

Each run (Pi cron, once a day):
  1. Call `bin/gh api -i /rate_limit` with GH_AUTH_NO_APP=1. bin/gh normally sends a short-lived
     GitHub App token; that variable makes it send the classic token instead. The wrapper reads and
     injects the token; this script never opens, prints or logs it, and never logs gh's output.
  2. Read the expiry header. Header missing (a token with no expiry has none) or the call failed:
     say so in the log, post nothing. One exception: the call failed with HTTP 401 (GitHub rejected
     the token, so it has expired or been revoked): post one line to #admin with the principal's mention.
  3. 14 days or fewer left: post one line to #admin naming the credential by its path, the expiry
     date and the days left. 3 days or fewer (or already expired): the line also mentions the principal.
Renewing the token is the owner's step and is not done here.

Exit 0: nothing to do, or a line was posted. Exit 1: the gh call failed for a reason other than
HTTP 401, or a post failed.
Test hooks (env): PAT_WATCH_GH (the gh command), PAT_WATCH_NOTIFY (the discord-notify command),
PAT_WATCH_NOW (an ISO time such as 2026-11-20T08:20:00Z).
--selftest: the negative control bin/verify-gates.sh runs. It drives this script as a subprocess
against a fake gh and a fake notify command and asserts it POSTS when the token is due, expired
or rejected, stays quiet when it is not, and exits 1 when the call or the post fails. Nothing
real is called and nothing is sent.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_LIB_DIR = str(Path(__file__).resolve().parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import household  # noqa: E402

WS = Path(os.environ.get("KARAKOS_HOME") or Path(__file__).resolve().parents[2])
CREDENTIAL = "~/.karakos/secrets/github-pat"


def _primary_mention() -> str:
    members = household._members()
    for uid, entry in members.items():
        if isinstance(entry, dict) and "owner" in (entry.get("roles") or []):
            return f"<@{uid}>"
    return ""


PRIMARY_MENTION = _primary_mention()
WARN_DAYS = 14
MENTION_DAYS = 3

_HEADER_RE = re.compile(r"^github-authentication-token-expiration:[ \t]*(.*?)[ \t\r]*$", re.I | re.M)
_EXPIRY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) UTC$")
_STATUS_RE = re.compile(r"^HTTP/\S+\s+(\d{3})", re.M)


def find_header(text: str) -> str | None:
    """The expiry header's value from `gh api -i` output, or None. Looks in the header block only."""
    head = re.split(r"\r?\n\r?\n", text, maxsplit=1)[0]
    m = _HEADER_RE.search(head)
    return m.group(1) if m else None


def parse_expiry(value: str) -> datetime | None:
    m = _EXPIRY_RE.match(value.strip())
    if not m:
        return None
    return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def days_left(expiry: datetime, now: datetime) -> int:
    """Whole days until expiry, rounded down. Negative once it has expired."""
    return math.floor((expiry - now).total_seconds() / 86400)


def decide(header_value: str | None, now: datetime, warn_days: int = WARN_DAYS,
           mention_days: int = MENTION_DAYS) -> dict:
    """Pure decision. Returns post (bool), mention (bool), days_left, expires, message, reason."""
    out = {"post": False, "mention": False, "days_left": None, "expires": None, "message": None}
    if header_value is None:
        return {**out, "reason": "no-header"}
    expiry = parse_expiry(header_value)
    if expiry is None:
        return {**out, "reason": "unparseable"}
    n = days_left(expiry, now)
    when = expiry.strftime("%Y-%m-%d %H:%M UTC")
    out.update(days_left=n, expires=when)
    if n > warn_days:
        return {**out, "reason": "not-due"}
    if expiry <= now:
        body = f"GitHub classic token in {CREDENTIAL} has expired (it expired {when})."
    else:
        unit = "day" if n == 1 else "days"
        body = f"GitHub classic token in {CREDENTIAL} expires {when}, {n} {unit} left."
    mention = n <= mention_days
    message = f"{PRIMARY_MENTION} {body}" if mention else body
    return {**out, "post": True, "mention": mention, "message": message, "reason": "due"}


def fetch_response() -> tuple[int | None, str]:
    """Run the gh call. Returns (exit code or None if it could not run, stdout)."""
    cmd = os.environ.get("PAT_WATCH_GH") or str(WS / "bin" / "gh")
    env = dict(os.environ, GH_AUTH_NO_APP="1")
    try:
        r = subprocess.run([cmd, "api", "-i", "/rate_limit"], env=env, capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return r.returncode, r.stdout


def post(message: str) -> bool:
    """Post one line to #admin. The text goes on stdin, never argv."""
    cmd = os.environ.get("PAT_WATCH_NOTIFY") or str(WS / "bin" / "discord-notify.sh")
    try:
        r = subprocess.run([cmd, "--kind", "alert", "--origin", "script", "admin", "--stdin"],
                           input=message, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _now() -> datetime:
    raw = os.environ.get("PAT_WATCH_NOW")
    if raw:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def main() -> int:
    now = _now()

    def log(msg: str) -> None:
        print(f"{now.strftime('%Y-%m-%dT%H:%M:%SZ')} github-pat-expiry-watch: {msg}")

    rc, text = fetch_response()
    header = find_header(text)
    status = _STATUS_RE.search(text)
    if header is None:
        if rc != 0 and status and status.group(1) == "401":
            message = (f"{PRIMARY_MENTION} GitHub rejected the classic token in {CREDENTIAL} (HTTP 401): "
                       "it has expired or been revoked.")
            if post(message):
                log("gh call was rejected with HTTP 401; posted to #admin")
                return 0
            log("gh call was rejected with HTTP 401 and discord-notify.sh failed; the warning was not posted")
            return 1
        if rc != 0:
            log(f"gh call failed (exit {rc}, HTTP {status.group(1) if status else 'n/a'}); nothing posted")
            return 1
        log("no Github-Authentication-Token-Expiration header in the response "
            "(a token with no expiry has none); nothing posted")
        return 0
    d = decide(header, now)
    if d["reason"] == "unparseable":
        log("expiry header is not in the form 'YYYY-MM-DD HH:MM:SS UTC'; nothing posted")
        return 0
    if not d["post"]:
        log(f"token expires {d['expires']}, {d['days_left']} days left; nothing to post")
        return 0
    if post(d["message"]):
        log(f"posted to #admin: {d['days_left']} days left, mention={'yes' if d['mention'] else 'no'}")
        return 0
    log("discord-notify.sh failed; the warning was not posted")
    return 1


def selftest() -> int:
    """Negative control: run this script against fakes and check every outcome. 0 = all held."""
    import tempfile

    expiry = "2026-12-06 19:38:36 UTC"

    def response(status: str, with_header: bool) -> str:
        head = f"HTTP/2.0 {status}\r\nContent-Type: application/json\r\n"
        if with_header:
            head += f"Github-Authentication-Token-Expiration: {expiry}\r\n"
        return head + "\r\n{}\n"

    # name, now, response, gh exit, notify exit, want exit, want a post, text the post must hold,
    # want the principal's mention in the post
    cases = [
        ("20 days left stays quiet", "2026-11-16T08:20:00Z", response("200 OK", True), 0, 0, 0, False, None, False),
        ("11 days left posts, no mention", "2026-11-25T08:20:00Z", response("200 OK", True), 0, 0, 0, True,
         "11 days left", False),
        ("2 days left posts with the mention", "2026-12-04T08:20:00Z", response("200 OK", True), 0, 0, 0, True,
         "2 days left", True),
        ("expired posts with the mention", "2026-12-07T08:20:00Z", response("200 OK", True), 0, 0, 0, True,
         "has expired", True),
        ("HTTP 401 posts with the mention", "2026-12-07T08:20:00Z", response("401 Unauthorized", False), 1, 0, 0,
         True, "HTTP 401", True),
        ("HTTP 500 exits 1, no post", "2026-11-25T08:20:00Z", response("500 Internal Server Error", False), 1, 0,
         1, False, None, False),
        ("no expiry header stays quiet", "2026-11-25T08:20:00Z", response("200 OK", False), 0, 0, 0, False, None,
         False),
        ("due but the post fails exits 1", "2026-11-25T08:20:00Z", response("200 OK", True), 0, 1, 1, True,
         "11 days left", False),
    ]
    bad = 0
    with tempfile.TemporaryDirectory(prefix="pat-watch-selftest-") as tmp:
        d = Path(tmp)
        fake_gh = d / "fake-gh"
        fake_gh.write_text('#!/bin/sh\nprintf %s "${GH_AUTH_NO_APP:-unset}" > "$FAKE_DIR/no_app"\n'
                           'cat "$FAKE_DIR/response"\nexit "$(cat "$FAKE_DIR/gh_rc")"\n')
        fake_notify = d / "fake-notify"
        fake_notify.write_text('#!/bin/sh\ncat >> "$FAKE_DIR/posted"\nexit "$(cat "$FAKE_DIR/notify_rc")"\n')
        fake_gh.chmod(0o700)
        fake_notify.chmod(0o700)
        for name, now, text, gh_rc, notify_rc, want_rc, want_post, needle, want_mention in cases:
            (d / "response").write_text(text)
            (d / "gh_rc").write_text(str(gh_rc))
            (d / "notify_rc").write_text(str(notify_rc))
            for stale in ("posted", "no_app"):
                (d / stale).unlink(missing_ok=True)
            env = dict(os.environ, PAT_WATCH_GH=str(fake_gh), PAT_WATCH_NOTIFY=str(fake_notify),
                       PAT_WATCH_NOW=now, FAKE_DIR=str(d))
            r = subprocess.run([sys.executable, str(Path(__file__).resolve())], env=env,
                               capture_output=True, text=True, timeout=120)
            posted = (d / "posted").read_text() if (d / "posted").exists() else ""
            no_app = (d / "no_app").read_text() if (d / "no_app").exists() else "not called"
            problems = []
            if r.returncode != want_rc:
                problems.append(f"exit {r.returncode}, wanted {want_rc}")
            if bool(posted) != want_post:
                problems.append("posted" if posted else "did not post")
            if needle and needle not in posted:
                problems.append(f"post lacks {needle!r}")
            if posted and CREDENTIAL not in posted:
                problems.append("post does not name the credential path")
            if posted and (PRIMARY_MENTION in posted) != want_mention:
                problems.append("mention present" if PRIMARY_MENTION in posted else "mention missing")
            if no_app != "1":
                problems.append(f"gh ran with GH_AUTH_NO_APP={no_app}, so it would read the App token")
            if problems:
                bad += 1
                print(f"  FAIL  {name}: {'; '.join(problems)}")
            else:
                print(f"  ok    {name}")
    print(f"selftest: {len(cases) - bad} of {len(cases)} cases held")
    return 1 if bad else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
