#!/usr/bin/env python3
"""hub-live-notice.py — one plain line to #admin when a hub change goes live.

Called by skills/dashboard-deploy/scripts/deploy.sh after a successful --from-ci
health check. Compares the previously deployed dashboard sha (state file)
with the new one, keeps the commits that touch user-visible paths, and posts one
line: "Live in the app now: <titles>."

  --repo-dir   git checkout of the dashboard (paths are read relative to it)
  --state      previous deployed sha (default ~/.karakos/state/hub-deployed-sha)
  --new-sha    the sha now live
  --channel    Discord channel name (default admin)
  --dry-run    print the message, or "no post: <reason>"; write nothing

Stdout is one status line: "posted", "skipped (<reason>)" or "failed (<reason>)".
Exit 0 for posted, skipped and dry-run; 1 when the post or git fails (the state
file keeps the old sha, so the next deploy reports the same commits again).
Nothing polls: this runs once per deploy.
"""
import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

VISIBLE_PREFIXES = ("app/", "components/", "public/")
EXCLUDED_PREFIXES = ("app/api/", "e2e/", "docs/")
EXCLUDED_SUFFIXES = (".test.ts", ".test.tsx")
MAX_TITLES = 4
# A leading "word: " prefix (lowercase, hyphens allowed) is a codename, not prose.
PREFIX_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*: ")
DEFAULT_STATE = "~/.karakos/state/hub-deployed-sha"
NOTIFY = Path(os.path.abspath(__file__)).parent / "discord-notify.sh"
NOTIFY_ENV = "HUB_LIVE_NOTICE_NOTIFY_CMD"  # test seam: a command to use instead of discord-notify.sh


class GitError(Exception):
    pass


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise GitError(r.stderr.strip() or f"git {args[0]} exit {r.returncode}")
    return r.stdout


def known(repo, sha):
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                       capture_output=True, text=True, timeout=60)
    return r.returncode == 0


def is_visible(path):
    if not path.startswith(VISIBLE_PREFIXES):
        return False
    if path.startswith(EXCLUDED_PREFIXES) or path.endswith(EXCLUDED_SUFFIXES):
        return False
    return True


def visible_titles(repo, prev, new):
    """Titles of the user-visible commits in prev..new, oldest first."""
    titles = []
    for line in git(repo, "log", "--reverse", "--format=%H%x09%s", f"{prev}..{new}").splitlines():
        sha, _, subject = line.partition("\t")
        # --relative: paths come back relative to repo, whether it is the repo root or a subdir.
        files = git(repo, "show", "--relative", "--name-only", "--format=", sha).splitlines()
        if any(is_visible(f) for f in files):
            titles.append(clean_title(subject, sha))
    return titles


def clean_title(subject, sha):
    title = PREFIX_RE.sub("", subject.strip(), count=1).strip() or subject.strip() or sha[:7]
    return title.rstrip(".").rstrip() or sha[:7]


def build_message(titles):
    body = "; ".join(titles[:MAX_TITLES])
    if len(titles) > MAX_TITLES:
        body += f" and {len(titles) - MAX_TITLES} more"
    return f"Live in the app now: {body}."


def decide(repo, prev, new):
    """(titles, None) to post; (None, reason) to record the sha without posting."""
    if not prev:
        return None, "first run, recorded"
    if prev == new:
        return None, "already live"
    if not known(repo, prev):
        return None, "previous sha not in repo, recorded"
    titles = visible_titles(repo, prev, new)
    if not titles:
        return None, "no user-visible commits"
    return titles, None


def post(message, channel):
    override = os.environ.get(NOTIFY_ENV)
    base = shlex.split(override) if override else ["bash", str(NOTIFY)]
    fd, path = tempfile.mkstemp(prefix="hub-live-notice-", suffix=".txt")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(message + "\n")
        r = subprocess.run([*base, channel, "--file", path], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"discord-notify: {e}"
    finally:
        os.unlink(path)
    if r.returncode != 0:
        return False, f"discord-notify exit {r.returncode}"
    return True, None


def read_state(path):
    return path.read_text().strip() if path.exists() else ""


def write_state(path, sha):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(sha + "\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-dir", required=True)
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--new-sha", required=True)
    ap.add_argument("--channel", default="admin")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    repo = Path(a.repo_dir)
    state = Path(os.path.expanduser(a.state))
    new = a.new_sha.strip()
    try:
        if not known(repo, new):
            print(f"failed (unknown sha {new} in {repo})")
            return 1
        titles, reason = decide(repo, read_state(state), new)
    except GitError as e:
        print(f"failed (git: {e})")
        return 1

    if titles is None:
        if a.dry_run:
            print(f"no post: {reason}")
        else:
            write_state(state, new)
            print(f"skipped ({reason})")
        return 0

    message = build_message(titles)
    if a.dry_run:
        print(message)
        return 0
    ok, why = post(message, a.channel)
    if not ok:
        print(f"failed ({why})")
        return 1
    write_state(state, new)
    print("posted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
