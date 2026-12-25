"""gh_owner_guard.py — refuse a known repo addressed under the wrong owner.

Why: an agent ran `gh pr view 997 -R wrong-owner/example-repo`. That repo belongs to
another org; GitHub redirected the request, so the wrong owner went
unnoticed. CLAUDE.md has the owner table but nothing enforced it. The table
lives in config/gh-repo-owners.json (repo name -> owner) and bin/gh calls this
guard before every gh invocation.

Only repos listed in the map are checked. Unknown repos pass. This is a guard
against a typo, not a security gate, so a missing or unparsable map fails open.

Usage:
    from gh_owner_guard import check
    msg = check(["pr", "view", "1", "-R", "wrong-owner/example-repo"], owners)

CLI (what bin/gh runs):
    python3 -I bin/lib/gh_owner_guard.py -- <gh args...>
    exit 0 = pass (or fail-open), exit 3 = wrong owner (message on stderr).

Two extra modes, used by bin/gh to stop an agent merging a PR another agent owns
(config/agent-owned-pr-prefixes.json: title prefix -> HIVE_IDENTITY allowed to merge):
    --merge-selector -- <gh args...>   prints `pr-merge` then the `gh pr view` selector
        arguments, one per line, when argv is a merge; prints nothing otherwise. Always exit 0.
    --merge-owner   reads GH_GUARD_PR_TITLE and HIVE_IDENTITY; exit 3 (message on stderr)
        when the title's prefix is owned by another agent, else exit 0.
    --merge-pending-ask   reads GH_GUARD_PR_NUMBER and GH_GUARD_PR_URL; exit 3 (message on
        stderr) when a pending ask in state/asks/ names that pull request, else exit 0.
        Why: an agent once read its own unanswered-looking merge ask as pending, then merged
        on a clean review and cancelled the ask as moot after the principal had answered.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[2] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

CONFIG_PATH = _paths.config_file("gh-repo-owners.json")
ALIASES_CONFIG_PATH = _paths.config_file("gh-repo-aliases.json")
NO_MERGE_CONFIG_PATH = _paths.config_file("no-github-merge-repos.json")
OWNED_PREFIX_CONFIG_PATH = CONFIG_PATH.with_name("agent-owned-pr-prefixes.json")
ASKS_DIR = _paths.state() / "asks"
NO_MERGE_OWNER = "mcarmody"

_N = r"[A-Za-z0-9_.-]+"
_OWNER_NAME_RE = re.compile(rf"({_N})/({_N})")
_URL_RE = re.compile(rf"(?:https?://)?(?:www\.)?github\.com/({_N})/({_N})/?")
_SCP_RE = re.compile(rf"(?:ssh://)?(?:[^@\s/]+@)?[^:/\s]+[:/]({_N})/({_N})/?")
_API_PATH_RE = re.compile(rf"/?repos/({_N})/({_N})")
_API_MERGE_RE = re.compile(rf"/?repos/({_N})/({_N})/pulls/[0-9]+/merge/?")
_URL_ARG_RE = re.compile(rf"https?://(?:www\.)?github\.com/({_N})/({_N})(?:/.*)?")

# Flags whose next token is a value. Their values are free text or unrelated
# data and are never inspected, except -R / --repo handled separately.
# KNOWN LIMIT: this list is hand-kept. A value flag missing from it leaves its
# value in the positionals, so a repo-shaped value can be misread as an operand
# (a false refusal, never a missed one) and the next real operand can shift.
# Add the flag here when that happens.
_VALUE_FLAGS = frozenset({
    "-b", "--body", "-t", "--title", "-F", "--body-file", "--field", "-f", "--raw-field",
    "-X", "--method", "-H", "--header", "-q", "--jq", "--template", "--input",
    "--hostname", "--cache", "-p", "--preview", "-a", "--assignee", "-l", "--label",
    "-m", "--milestone", "--base", "--head", "-B", "-d", "--description",
    "--homepage", "--branch", "--default-branch", "--add-topic", "--remove-topic",
    "--visibility", "--remote-name", "--org", "--json", "--comment", "--message",
    "--subject", "--reviewer", "--project", "--search", "-S", "--state", "-s",
    "--author", "--limit", "-L", "--env", "--ref", "--name", "--notes", "--notes-file",
    "--editor", "--delete-branch-name",
})
# Flags of `gh pr merge` that take a value. Not _VALUE_FLAGS: there `-s` is a value flag,
# but `gh pr merge -s 12` means squash.
_MERGE_VALUE_FLAGS = frozenset({
    "-b", "--body", "-F", "--body-file", "-t", "--subject", "-A", "--author-email",
    "--match-head-commit", "-R", "--repo",
})
_API_MERGE_SELECT_RE = re.compile(rf"/?repos/({_N})/({_N})/pulls/([0-9]+)/merge/?")
_REPO_SUBCOMMANDS = frozenset({"view", "clone", "edit", "delete", "fork", "sync"})


def _strip_git(name: str) -> str:
    return name[:-4] if name.endswith(".git") else name


def _parse_repo_value(value: str) -> tuple[str, str] | None:
    """-R / --repo value: OWNER/NAME or a github.com/OWNER/NAME URL."""
    if value.startswith("="):  # `-R=OWNER/NAME` (short flag with '=')
        value = value[1:]
    m = _OWNER_NAME_RE.fullmatch(value) or _URL_RE.fullmatch(value)
    if not m:
        return None
    return m.group(1), _strip_git(m.group(2))


def _positionals(argv: list[str]) -> list[str]:
    """Non-flag tokens, skipping known value-flag values; stops at a bare --."""
    out: list[str] = []
    skip = False
    for tok in argv:
        if skip:
            skip = False
            continue
        if tok == "--":
            break
        if tok.startswith("-") and tok != "-":
            if tok in _VALUE_FLAGS or tok in ("-R", "--repo"):
                skip = True
            continue
        out.append(tok)
    return out


def _addressed_repos(argv: list[str]) -> list[tuple[str, str]]:
    """Repos argv addresses: --repo/-R values, the repo operand of `gh repo <verb>`,
    the path of `gh api`, and a bare github.com URL operand directly after
    `gh <group> <verb>`. Free-text flag values (--body, --title, ...) are never checked."""
    found: list[tuple[str, str]] = []

    def add(pair):
        if pair:
            found.append(pair)

    skip = False
    for i, tok in enumerate(argv):
        if skip:
            skip = False
            continue
        if tok == "--":
            break
        if tok in ("-R", "--repo"):
            if i + 1 < len(argv):
                add(_parse_repo_value(argv[i + 1]))
            skip = True
        elif tok.startswith("--repo="):
            add(_parse_repo_value(tok[len("--repo="):]))
        elif tok.startswith("-R") and not tok.startswith("--") and len(tok) > 2:
            add(_parse_repo_value(tok[2:]))
        elif tok in _VALUE_FLAGS:
            skip = True

    pos = _positionals(argv)
    if len(pos) >= 2 and pos[0] == "repo" and pos[1] in _REPO_SUBCOMMANDS and len(pos) >= 3:
        add(_parse_repo_value(pos[2]))
    elif pos[:1] == ["api"] and len(pos) >= 2:
        m = _API_PATH_RE.match(pos[1]) if pos[1].lstrip("/").startswith("repos/") else None
        if m:
            add((m.group(1), _strip_git(m.group(2))))
    # `gh pr view https://github.com/OWNER/NAME/pull/N`: URL directly after group + verb.
    if len(argv) >= 3 and not argv[0].startswith("-") and not argv[1].startswith("-"):
        m = _URL_ARG_RE.fullmatch(argv[2])
        if m:
            add((m.group(1), _strip_git(m.group(2))))
    return found


def check(argv: list[str], owners: dict, env: dict | None = None,
          aliases: dict | None = None) -> str | None:
    """Return a refusal message if argv (or GH_REPO in env) names a known repo under the
    wrong owner, else None.

    KNOWN LIMIT: a same-name fork under another owner (e.g. someone/example-repo) is
    refused too, with no override; the map is keyed by repo name only. Use the
    real gh binary directly for a genuine fork.
    """
    known = {str(name).lower(): str(owner) for name, owner in owners.items()}
    alias_map = {str(k).lower(): str(v) for k, v in (aliases or {}).items()}
    addressed = _addressed_repos(list(argv))
    gh_repo = (os.environ if env is None else env).get("GH_REPO")
    if gh_repo:
        pair = _parse_repo_value(gh_repo.strip())
        if pair:
            addressed.append(pair)
    for owner, name in addressed:
        correct = known.get(name.lower())
        if correct is None:
            # A project codename is not a repo name (the
            # agent queried the codename as though it were a repository).
            real = alias_map.get(name.lower())
            if real:
                return (
                    f"gh-owner-guard: {owner}/{name} is a codename, not a repo. "
                    f"The repo is {real}. Use -R {real}."
                )
            continue
        if owner.lower() != correct.lower():
            return (
                f"gh-owner-guard: {owner}/{name} is the wrong owner; {name} belongs to "
                f"{correct}. Use -R {correct}/{name}."
            )
    return None


def _unskipped_repo_flags(argv: list[str]) -> list[tuple[str, str]]:
    """-R/--repo values from a plain scan that does not skip value-flag operands.

    _addressed_repos skips the token after any hand-kept value flag. That is wrong for
    merge flags that share a letter with one (`gh pr merge -s -R o/r`: -s is --squash
    but also --state), which would hide the repo. For merge refusal, over-matching is
    the safe direction.
    """
    found: list[tuple[str, str]] = []
    for i, tok in enumerate(argv):
        if tok == "--":
            break
        if tok in ("-R", "--repo") and i + 1 < len(argv):
            pair = _parse_repo_value(argv[i + 1])
        elif tok.startswith("--repo="):
            pair = _parse_repo_value(tok[len("--repo="):])
        elif tok.startswith("-R") and not tok.startswith("--") and len(tok) > 2:
            pair = _parse_repo_value(tok[2:])
        else:
            continue
        if pair:
            found.append(pair)
    return found


def _git_origin_repo() -> tuple[str, str] | None:
    """OWNER/NAME of the cwd's `origin` remote. None on any failure (fails open)."""
    try:
        r = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    url = r.stdout.strip()
    m = _URL_RE.fullmatch(url) or _SCP_RE.fullmatch(url)
    if not m:
        return None
    return m.group(1), _strip_git(m.group(2))


def check_no_merge(argv: list[str], repos: dict, env: dict | None = None) -> str | None:
    """Refuse a GitHub-side merge of a PR in a listed no-merge repo, else None.

    `repos` maps repo name -> reason (config/no-github-merge-repos.json). Owner must be
    NO_MERGE_OWNER. Refused: `gh pr merge` naming the repo by -R/--repo, then GH_REPO,
    then (when no repo is named at all) the cwd's origin remote; and `gh api` on
    repos/<owner>/<name>/pulls/<n>/merge. Fails open on anything unparsable.
    """
    lookup = {str(name).lower(): str(reason) for name, reason in repos.items()}
    if not lookup:
        return None
    args = list(argv)
    pos = _positionals(args)
    if pos[:2] == ["pr", "merge"]:
        addressed = _addressed_repos(args) + _unskipped_repo_flags(args)
        if not addressed:
            gh_repo = (os.environ if env is None else env).get("GH_REPO")
            pair = _parse_repo_value(gh_repo.strip()) if gh_repo else None
            if pair:
                addressed.append(pair)
        if not addressed:
            origin = _git_origin_repo()
            if origin:
                addressed.append(origin)
    elif pos[:1] == ["api"] and len(pos) >= 2:
        m = _API_MERGE_RE.fullmatch(pos[1])
        addressed = [(m.group(1), _strip_git(m.group(2)))] if m else []
    else:
        return None
    for owner, name in addressed:
        reason = lookup.get(name.lower())
        if reason is not None and owner.lower() == NO_MERGE_OWNER.lower():
            return (
                f"gh-merge-guard: {NO_MERGE_OWNER}/{name} must not be merged on GitHub. "
                f"{reason}"
            )
    return None


def merge_selector(argv: list[str]) -> list[str] | None:
    """Arguments that make `gh pr view <them>` name the PR argv would merge, else None.

    `gh pr merge [<number>|<url>|<branch>] [flags]` -> [<pr>?] [-R OWNER/NAME]; `gh api
    repos/OWNER/NAME/pulls/N/merge` -> [N, -R, OWNER/NAME]. Not a merge -> None.
    """
    toks: list[str] = []
    repo: tuple[str, str] | None = None
    skip = False
    for i, tok in enumerate(argv):
        if skip:
            skip = False
            continue
        if tok == "--":
            break
        if tok.startswith("-") and tok != "-":
            if tok in ("-R", "--repo"):
                if i + 1 < len(argv):
                    repo = _parse_repo_value(argv[i + 1]) or repo
                skip = True
            elif tok.startswith("--repo="):
                repo = _parse_repo_value(tok[len("--repo="):]) or repo
            elif tok.startswith("-R") and not tok.startswith("--") and len(tok) > 2:
                repo = _parse_repo_value(tok[2:]) or repo
            elif tok in _MERGE_VALUE_FLAGS:
                skip = True
            continue
        toks.append(tok)
    if toks[:2] == ["pr", "merge"]:
        out = toks[2:3]
        if repo:
            out += ["-R", f"{repo[0]}/{repo[1]}"]
        return out
    api = _positionals(list(argv))  # `gh api` takes -X/-f/-H values, unlike `pr merge`
    if api[:1] == ["api"] and len(api) >= 2:
        m = _API_MERGE_SELECT_RE.fullmatch(api[1])
        if m:
            return [m.group(3), "-R", f"{m.group(1)}/{_strip_git(m.group(2))}"]
    return None


def check_owned_merge(title: str, identity: str, prefixes: dict) -> str | None:
    """Refuse when title starts with a prefix owned by an identity other than `identity`.

    `prefixes` maps title prefix -> owning HIVE_IDENTITY (config/agent-owned-pr-prefixes.json).
    Empty identity (a person at a terminal) or empty title passes. Longest prefix wins.
    """
    if not identity or not title:
        return None
    matches = [p for p in prefixes if p and title.startswith(p)]
    if not matches:
        return None
    prefix = max(matches, key=len)
    owner = prefixes[prefix]
    if owner == identity:
        return None
    return (
        f'gh-merge-guard: this pull request\'s title starts with "{prefix}", so only {owner} '
        "merges it (config/agent-owned-pr-prefixes.json). Leave it open and take other work."
    )


_PR_URL_RE = re.compile(rf"github\.com/({_N})/({_N})/pull/([0-9]+)")


def _ask_text(ask: dict) -> str:
    """The parts of an ask a principal reads: title, problem and each option."""
    parts = [str(ask.get("title") or ""), str(ask.get("problem") or "")]
    for opt in ask.get("options") or []:
        if isinstance(opt, dict):
            parts += [str(opt.get("label") or ""), str(opt.get("rationale") or "")]
        else:
            parts.append(str(opt))
    return "\n".join(parts)


def _word(name: str) -> str:
    """`name` as a whole repo name: `karakos` never matches inside `karakos-app`."""
    return rf"(?<![\w.-]){re.escape(name)}(?![\w-])"


def ask_names_pr(text: str, owner: str, name: str, number: int, known_names=()) -> bool:
    """True when `text` refers to pull request `number` of owner/name.

    A GitHub pull URL or `name#N` names it outright. `PR #N`, `PR N` or `pull request #N`
    names it when the text mentions `name`, or mentions no other known repo name at all.
    """
    n = str(int(number))
    for m in _PR_URL_RE.finditer(text):
        if (m.group(1).lower(), _strip_git(m.group(2)).lower(), m.group(3)) == (owner.lower(), name.lower(), n):
            return True
    if re.search(_word(name) + rf"#{n}(?!\d)", text, re.I):
        return True
    if not re.search(rf"\b(?:PR|pull[ \t]+request)[ \t]*#?{n}(?!\d)", text, re.I):
        return False
    if re.search(_word(name), text, re.I):
        return True
    others = [k for k in known_names if k and k.lower() != name.lower()]
    return not any(re.search(_word(k), text, re.I) for k in others)


def check_pending_ask_merge(pr_url: str, asks_dir: Path, known_names=()) -> str | None:
    """Refuse a merge while a pending ask names the pull request at `pr_url`."""
    m = _PR_URL_RE.search(pr_url or "")
    if not m:
        return None
    owner, name, number = m.group(1), _strip_git(m.group(2)), int(m.group(3))
    try:
        paths = sorted(asks_dir.glob("*.json"))
    except OSError:
        return None
    for path in paths:
        try:
            ask = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(ask, dict) or ask.get("status") != "pending":
            continue
        if ask_names_pr(_ask_text(ask), owner, name, number, known_names):
            ask_id = ask.get("id") or path.stem
            return (
                f'gh-merge-guard: ask {ask_id} ("{ask.get("title", "")}") is still pending and names '
                f"{owner}/{name} PR #{number}. A principal has not answered it, and a clean review "
                f"does not answer it. Wait for the answer (state/asks/{path.name}), then merge only "
                "as answered. If the principal answered in chat, record it first with "
                f"`bin/ask.py resolve {ask_id} --note <what they decided>` (NIENNA N-2026-11-10-104)."
            )
    return None


def _load_owners(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--merge-selector"]:
        try:
            sel = merge_selector(args[2:] if args[1:2] == ["--"] else args[1:])
            if sel is not None:
                sys.stdout.write("".join(f"{line}\n" for line in ["pr-merge", *sel]))
        except Exception:  # noqa: BLE001 - this mode must never fail the wrapper
            pass
        return 0
    if args[:1] == ["--merge-owner"]:
        prefixes = _load_owners(OWNED_PREFIX_CONFIG_PATH) or {}
        msg = check_owned_merge(os.environ.get("GH_GUARD_PR_TITLE", ""), os.environ.get("HIVE_IDENTITY", ""), prefixes)
        if msg:
            print(msg, file=sys.stderr)
            return 3
        return 0
    if args[:1] == ["--merge-pending-ask"]:
        try:
            ws = os.environ.get("AMOS_WORKSPACE")  # bin/ask.py's own override
            asks = Path(os.environ.get("GH_GUARD_ASKS_DIR") or (Path(ws) / "state" / "asks" if ws else ASKS_DIR))
            names = list((_load_owners(CONFIG_PATH) or {}).keys())
            msg = check_pending_ask_merge(os.environ.get("GH_GUARD_PR_URL", ""), asks, names)
        except Exception:  # noqa: BLE001 - fail open: a guard error never blocks a merge
            msg = None
        if msg:
            print(msg, file=sys.stderr)
            return 3
        return 0
    if args[:1] == ["--"]:
        args = args[1:]
    owners = _load_owners(CONFIG_PATH)
    msg = check(args, owners, aliases=_load_owners(ALIASES_CONFIG_PATH)) if owners is not None else None
    if msg is None:
        no_merge = _load_owners(NO_MERGE_CONFIG_PATH)
        msg = check_no_merge(args, no_merge) if no_merge is not None else None
    if msg:
        print(msg, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
