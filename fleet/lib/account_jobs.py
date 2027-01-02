"""Open account jobs: which sites an Amos session is signing in to right now (spec
specs/2026-12-27-hama-own-account-notices.md).

HÁMA holds a sign-in code or password notice from a site only while a job for that site is open, and the hold is
30 minutes at most. A real warning must never be lost, so everything here leans to "no job": a bad domain or
session is refused, a closed or expired job stops matching, and a registry that cannot be read raises (the caller
then posts the notice as before).

The registry is a JSON list at `state/account-jobs.json` (ACCOUNT_JOBS_FILE overrides it), written under a
flock with a temporary file and `os.replace`, mode 0600. It holds no code and no password.
"""
import fcntl
import json
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import paths

STAMP = "%Y-%m-%dT%H:%M:%SZ"
MIN_MINUTES, MAX_MINUTES = 1, 120
CLOSE_GRACE = timedelta(minutes=5)     # mail runs late: a closed job still matches mail this long after
KEEP_EXPIRED = timedelta(days=7)
SESSION_RE = re.compile(r"amos(-[a-z]+)?")
CHANNEL_RE = re.compile(r"[0-9]{15,22}")
LABEL_RE = re.compile(r"[a-z0-9-]+")
# Anyone can write from these, so a job for one would hold a stranger's mail.
OPEN_MAIL_PROVIDERS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "me.com",
    "aol.com", "proton.me", "protonmail.com",
})
# Country suffixes under which anyone can register (co.uk, com.au, co.jp, ...): a job for one would cover every
# company there. services/steel-relay/fill.mjs `senderDomain` holds the same rule.
PUBLIC_SUFFIX_RE = re.compile(r"(co|com|net|org|gov|edu|ac|me)\.[a-z]{2}")


def registry_path() -> Path:
    explicit = os.environ.get("ACCOUNT_JOBS_FILE", "").strip()
    return Path(explicit) if explicit else paths.state() / "account-jobs.json"


def _stamp(dt) -> str:
    return dt.astimezone(timezone.utc).strftime(STAMP)


def _parse(value) -> datetime:
    """A STAMP or ISO time as an aware UTC datetime; a time with no zone is UTC. Raises on anything else."""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def check_domain(domain) -> str:
    """The domain lowercased, or ValueError when a job may not cover it."""
    d = str(domain or "").lower()
    labels = d.split(".")
    if len(labels) < 2 or not all(LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError(f"not a domain: {d!r}")
    if d in OPEN_MAIL_PROVIDERS:
        raise ValueError(f"{d} is a mail provider anyone can write from")
    if PUBLIC_SUFFIX_RE.fullmatch(d):
        raise ValueError(f"{d} is a public suffix, not a site")
    return d


def _read(path: Path) -> list:
    """The jobs on file. A missing file is no job; anything unreadable or not a list raises."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return []
    jobs = json.loads(text)
    if not isinstance(jobs, list):
        raise ValueError("account jobs file is not a list")
    return jobs


def _write(path: Path, jobs: list, now) -> None:
    kept = [j for j in jobs if _parse(j["expires_at"]) > now - KEEP_EXPIRED]
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")  # mkstemp makes it 0600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(kept, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def _locked():
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path.parent / "account-jobs.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield path
    finally:
        os.close(fd)


def open_job(domains, session, channel=None, why="", minutes=60, now=None) -> str:
    """Open a job, or extend the open one with the same domains, session and channel. Returns its id."""
    now = now or datetime.now(timezone.utc)
    if not MIN_MINUTES <= int(minutes) <= MAX_MINUTES:
        raise ValueError(f"minutes must be {MIN_MINUTES} to {MAX_MINUTES}")
    wanted = sorted({check_domain(d) for d in domains})
    if not wanted:
        raise ValueError("a job needs a domain")
    if not SESSION_RE.fullmatch(str(session or "")):
        raise ValueError("session must be amos or amos-<name>")
    channel = str(channel) if channel else None
    if channel is not None and not CHANNEL_RE.fullmatch(channel):
        raise ValueError("channel must be a Discord channel id")
    expires = _stamp(now + timedelta(minutes=int(minutes)))
    with _locked() as path:
        jobs = _read(path)
        for job in jobs:
            if (job["closed_at"] is None and _parse(job["expires_at"]) > now and sorted(job["domains"]) == wanted
                    and job["session"] == session and job["channel"] == channel):
                job["expires_at"] = max(job["expires_at"], expires)
                job["why"] = why or job["why"]
                _write(path, jobs, now)
                return job["id"]
        job_id = "aj-" + secrets.token_hex(4)
        jobs.append({"id": job_id, "domains": wanted, "session": session, "channel": channel, "why": str(why or ""),
                     "opened_at": _stamp(now), "expires_at": expires, "closed_at": None})
        _write(path, jobs, now)
    return job_id


def close_job(job_id, now=None) -> bool:
    """Set `closed_at` on the job (a second close keeps the first time). False when there is no such job."""
    now = now or datetime.now(timezone.utc)
    with _locked() as path:
        jobs = _read(path)
        for job in jobs:
            if job["id"] == job_id:
                job["closed_at"] = job["closed_at"] or _stamp(now)
                _write(path, jobs, now)
                return True
    return False


def open_jobs(now=None) -> list:
    """The jobs that are neither closed nor expired."""
    now = now or datetime.now(timezone.utc)
    return [j for j in _read(registry_path()) if j["closed_at"] is None and _parse(j["expires_at"]) > now]


def find_job(sender_id, received_at) -> dict | None:
    """The newest job whose domain covers the sender's host and whose window holds `received_at`."""
    parts = str(sender_id or "").split("@")
    if len(parts) != 2 or not parts[1]:
        return None
    host = parts[1].lower()
    at = _parse(received_at)
    found = None
    for job in _read(registry_path()):
        if not any(host == d or host.endswith("." + d) for d in job["domains"]):
            continue
        end = _parse(job["expires_at"])
        if job["closed_at"] is not None:
            end = min(end, _parse(job["closed_at"]) + CLOSE_GRACE)
        if not _parse(job["opened_at"]) <= at <= end:
            continue
        if found is None or _parse(job["opened_at"]) >= _parse(found["opened_at"]):
            found = job
    return found
