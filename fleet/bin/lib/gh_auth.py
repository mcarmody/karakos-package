"""gh_auth.py — ephemeral GitHub credential injection + log sanitization.

Why: no plaintext credential store, neither ~/.git-credentials nor gh's own
config. Every git/gh
subprocess call reads the token fresh from the token file and
injects it for that one call only:
  - git: GIT_CONFIG_KEY_0/VALUE_0 env vars setting http.extraHeader (same
    ephemeral effect as `-c http.extraHeader=...`, but the token never
    appears in argv, so it can't leak via a bystander `ps aux`).
  - gh:  GH_TOKEN env var, which gh honors without touching hosts.yml.

Since 2026-11-08, when an owner is known (passed explicitly or inferred from
the git/gh args and the cwd's origin remote) the token is a 1-hour GitHub App
installation token minted by bin/gh-app-token; if that fails, the owner has
no installation (uninstalled owners), or no owner can be inferred, the PAT is used.

Usage (sys.path.insert(0, str(WORKSPACE / "bin" / "lib")) first, per the
existing convention in stop-hook-capture.py / stop-hook-worker.py):
    from gh_auth import git_authed, gh_authed, sanitize_text

    out = git_authed(["fetch", "origin"], capture_output=True, text=True)
    out = gh_authed(["pr", "view", "42", "--repo", "owner/repo", "--json", "title"],
                     capture_output=True, text=True)
    log(sanitize_text(out.stderr))
"""
from __future__ import annotations

import base64
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

SECRET_FILE = Path(
    os.environ.get("GH_AUTH_SECRET_FILE", os.path.expanduser("~/.karakos/secrets/github-pat"))
)

_TOKEN_SHAPE_RE = re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")
_AUTH_HEADER_RE = re.compile(r"(Authorization:\s*(?:Basic|Bearer)\s+)\S+", re.IGNORECASE)

_registered_secrets: list[str] = []


APP_TOKEN_BIN = Path(os.path.abspath(__file__)).parent.parent / "gh-app-token"

_OWNER_RE = re.compile(r"^[A-Za-z0-9-]+$")


def _app_token(owner: str) -> Optional[str]:
    """Installation token for `owner` from bin/gh-app-token, or None for any
    failure (not installed, kill switch, missing files, timeout) — None means
    "use the PAT"."""
    try:
        r = subprocess.run(
            [str(APP_TOKEN_BIN), owner],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    tok = (r.stdout or "").strip()
    return tok if r.returncode == 0 and tok else None


def read_token(owner: Optional[str] = None) -> str:
    """Read the token fresh for this call. With an owner, try the GitHub App
    installation token first, then fall back to the PAT file. No caching in
    this process — no daemon, no resident copy, matching the ephemeral-
    injection design (report §4a); bin/gh-app-token keeps its own 0600 cache."""
    token = _app_token(owner) if owner else None
    if not token:
        token = SECRET_FILE.read_text().strip()
    register_secret(token)
    return token


def register_secret(value: str) -> None:
    """Register a literal secret value for masking in sanitize_text(), even
    if it doesn't match the regex shape (e.g. already base64-wrapped)."""
    if value and value not in _registered_secrets:
        _registered_secrets.append(value)


def sanitize_text(text: str) -> str:
    """Mask token-shaped substrings and any registered literal secret value.
    Call this on subprocess stdout/stderr before it reaches a log file or a
    JSONL audit trail."""
    if not text:
        return text
    out = _TOKEN_SHAPE_RE.sub("***REDACTED-TOKEN***", text)
    out = _AUTH_HEADER_RE.sub(r"\1***REDACTED***", out)
    for secret in _registered_secrets:
        if secret:
            out = out.replace(secret, "***REDACTED-TOKEN***")
    return out


def owner_from_url(url: str) -> Optional[str]:
    """Owner from https://github.com/<o>/..., git@github.com:<o>/... or
    ssh://git@github.com/<o>/...; None otherwise."""
    m = re.match(
        r"^(?:https?://(?:[^/@]*@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+)/",
        url or "",
    )
    if not m or not _OWNER_RE.match(m.group(1)):
        return None
    return m.group(1)


def _owner_from_remote(remote: str, cwd=None) -> Optional[str]:
    if "://" in remote or re.match(r"^[^/\s]+@[^:/\s]+:", remote):
        return owner_from_url(remote)
    try:
        r = subprocess.run(
            ["git", "remote", "get-url", remote],
            capture_output=True, text=True, timeout=5, cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return owner_from_url(r.stdout.strip())


_GIT_VALUE_GLOBALS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_GIT_VALUE_OPTS = {
    "--depth", "--deepen", "--shallow-since", "--shallow-exclude", "-j", "--jobs", "-o",
    "--push-option", "--upload-pack", "--receive-pack", "--exec", "--server-option", "--sort",
}
_GIT_REMOTE_SUBS = {
    "add", "remove", "rm", "rename", "set-url", "get-url", "show", "update", "prune",
    "set-head", "set-branches",
}


def owner_from_git_args(args: list, cwd=None) -> Optional[str]:
    """Infer the owner a git command talks to. clone: first URL-looking arg;
    fetch/pull/push/ls-remote/remote: next non-option arg (remote name or URL),
    else origin; -C <dir> is honoured for the name lookup. Else None (PAT)."""
    args = [str(a) for a in args]
    cdir = cwd
    sub = None
    i = 0
    while i < len(args):
        a = args[i]
        if sub is None:
            if a in _GIT_VALUE_GLOBALS:
                if a == "-C" and i + 1 < len(args):
                    d = args[i + 1]
                    cdir = d if cdir is None or os.path.isabs(d) else os.path.join(str(cdir), d)
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            if a not in ("clone", "fetch", "pull", "push", "ls-remote", "remote"):
                return None
            sub = a
            i += 1
            continue
        if sub == "clone":
            if "://" in a or re.match(r"^git@[^:/\s]+:", a):
                return owner_from_url(a)
            i += 1
            continue
        if a in _GIT_VALUE_OPTS:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        if sub == "remote" and a in _GIT_REMOTE_SUBS:
            i += 1
            continue
        return _owner_from_remote(a, cdir)
    if sub is None or sub == "clone":
        return None
    return _owner_from_remote("origin", cdir)


_GH_OWNERLESS = {"search", "auth", "gist", "status", "codespace", "config", "alias",
                 "extension", "ssh-key", "gpg-key"}
# Need permissions the App was not granted: keep the PAT, even with --repo.
_GH_NO_APP = {"secret", "variable", "ruleset", "project", "org"}
# `gh repo <action>` that needs the administration permission (not granted).
_GH_REPO_ADMIN = {"create", "delete", "edit", "rename", "archive", "unarchive", "fork",
                  "deploy-key"}


def owner_from_gh_args(args: list, cwd=None) -> Optional[str]:
    """Infer the owner a gh command targets, first match wins: --repo X/Y,
    --repo=X/Y, -R X/Y; any github.com URL arg; `gh repo <action> OWNER/REPO`
    (and `gh repo list OWNER`); for `gh api` the first repos/<o>/ or orgs/<o>/
    path; else the cwd's origin remote. Owner-less commands (`gh api user`,
    `gh search`, ...) and anything with @me (an installation token cannot
    resolve the viewer) -> None (PAT)."""
    args = [str(a) for a in args]
    if any("@me" in a for a in args):
        return None
    lead = [a for a in args if not a.startswith("-")][:3]
    if lead and lead[0] in _GH_NO_APP:
        return None
    if lead[:1] == ["repo"] and len(lead) >= 2:
        if lead[1] in _GH_REPO_ADMIN:
            return None
        if lead[1] == "list":
            i = args.index("list")
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                return None   # viewer-scoped: an installation token has no viewer
    repo = None
    pos = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--repo", "-R") and i + 1 < len(args):
            repo = args[i + 1]
            break
        if a.startswith("--repo="):
            repo = a[len("--repo="):]
            break
        if not a.startswith("-"):
            pos.append(a)
        i += 1
    if repo:
        if "://" in repo or repo.startswith("git@"):
            return owner_from_url(repo)
        parts = repo.split("/")
        if len(parts) >= 3:
            parts = parts[1:]   # HOST/OWNER/REPO
        return parts[0] if parts and _OWNER_RE.match(parts[0]) else None
    for a in args:
        if "://github.com/" in a:
            o = owner_from_url(a)
            if o:
                return o
    first = pos[0] if pos else None
    if first == "api":
        for a in args:
            m = re.match(r"^/?(?:repos|orgs)/([^/]+)/", a)
            if m and _OWNER_RE.match(m.group(1)):
                return m.group(1)
        return None
    if first is None or first in _GH_OWNERLESS:
        return None
    if first == "repo" and len(pos) >= 3:
        third = pos[2]
        if "/" in third:
            o = third.split("/")[0]
        elif pos[1] == "list":
            o = third
        else:
            return None
        return o if _OWNER_RE.match(o) else None
    return _owner_from_remote("origin", cwd)


def _git_config_env(base_env: Optional[dict] = None, owner: Optional[str] = None) -> dict:
    token = read_token(owner)
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = dict(base_env if base_env is not None else os.environ)
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "http.extraHeader"
    env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {basic}"
    return env


def git_authed(args: list, owner: Optional[str] = None, **kwargs) -> subprocess.CompletedProcess:
    """Run `git <args>` against a remote with an ephemeral Authorization
    header, read fresh for this call only. Use for any git subcommand that
    talks to a remote (fetch/push/clone/ls-remote). Local-only commands
    (status/log/diff/commit) don't need this — call subprocess.run(["git",
    ...]) directly. `owner` picks the GitHub App installation; default is
    inferred from args (and the cwd= kwarg), else the PAT."""
    kwargs = dict(kwargs)
    if owner is None:
        owner = owner_from_git_args(args, kwargs.get("cwd"))
    kwargs["env"] = _git_config_env(kwargs.get("env"), owner)
    return subprocess.run(["git", *args], **kwargs)


def gh_env(base_env: Optional[dict] = None, owner: Optional[str] = None) -> dict:
    """Return an environment dict with GH_TOKEN set from a freshly-read
    token, for a subprocess.run(..., env=...) call. gh honors
    GH_TOKEN/GITHUB_TOKEN without touching ~/.config/gh/hosts.yml."""
    env = dict(base_env if base_env is not None else os.environ)
    env["GH_TOKEN"] = read_token(owner)
    return env


def gh_authed(args: list, gh_bin: str = "gh", owner: Optional[str] = None, **kwargs) -> subprocess.CompletedProcess:
    """Run `gh <args>` with GH_TOKEN sourced fresh for this call only. Pass
    gh_bin="/usr/bin/gh" for callers (e.g. cron scripts) that avoid relying on
    $PATH. `owner` picks the GitHub App installation; default is inferred from
    args (and the cwd= kwarg), else the PAT."""
    kwargs = dict(kwargs)
    if owner is None:
        owner = owner_from_gh_args(args, kwargs.get("cwd"))
    kwargs["env"] = gh_env(kwargs.get("env"), owner)
    return subprocess.run([gh_bin, *args], **kwargs)
