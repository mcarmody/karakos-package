"""GitHub: confirm a token and the repositories it should read. Only GET."""
from __future__ import annotations

import re

from . import CheckResult, ConnectorError, checked, one_line, request, split_list

API = "https://api.github.com"
MAX_REPOS = 20
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+")


def _get(token: str, path: str):
    return request("GET", API + path, plain_http="loopback",
                   headers={"Authorization": f"Bearer {token}",
                            "Accept": "application/vnd.github+json",
                            "X-GitHub-Api-Version": "2022-11-28"})


@checked
def check(answers) -> CheckResult:
    token = (answers.get("github_token") or "").strip()
    if not token:
        raise ConnectorError("Enter a GitHub token.")
    repos = split_list(answers.get("github_repos"))
    if len(repos) > MAX_REPOS:
        raise ConnectorError(f"List at most {MAX_REPOS} repositories.")
    for repo in repos:
        if not _REPO.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
            raise ConnectorError("Write each repository as owner/name, one a line.")
    user = _get(token, "/user")
    if user.status == 401:
        raise ConnectorError("GitHub refused the token. Make a new one.")
    if user.status != 200:
        raise ConnectorError("GitHub did not accept the request. Try again later.")
    login = one_line((user.json() or {}).get("login"), 100)
    missing = [repo for repo in repos if _get(token, f"/repos/{repo}").status != 200]
    details = {"login": login, "repos": [r for r in repos if r not in missing], "missing": missing}
    if missing:
        return CheckResult(False, f"Signed in as {login}, but the token cannot read: "
                                  f"{', '.join(missing)}.", details)
    noun = "repository" if len(repos) == 1 else "repositories"
    return CheckResult(True, f"Connected as {login}. {len(repos)} {noun} can be read.", details)
