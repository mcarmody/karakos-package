#!/usr/bin/env python3
"""
Agent Test Harness — Validates agent workflow mechanics.

SUPERSEDED 2026-05-25: Depends on bin/kothar-analytics.py (deleted) and
~/.karakos/data/kothar-analytics.db (cold since 2026-02-25). The harness
will fail when invoked. Retained as reference for any equivalent test
tooling built on top of build_queue.db.

Checks branch hygiene, commit quality, spec compliance, analytics integration,
and communication protocol after an agent completes a task.

Usage:
    agent-test-harness.py --branch kothar/some-feature [--spec inbox/kothar/some-spec.md]
    agent-test-harness.py --agent kothar --recent
"""

import argparse
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

DATA_DIR = Path.home() / ".karakos" / "data"
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
WORKSPACE = _paths.home()
ANALYTICS_DB = DATA_DIR / "kothar-analytics.db"
AGENT_SERVER_DB = DATA_DIR / "agent-server.db"

# Commit messages that indicate low-quality commits
WIP_PATTERNS = re.compile(
    r"^(wip|fixup|squash|tmp|temp|test|asdf|xxx|todo)[\s!.]*$",
    re.IGNORECASE,
)


class Check:
    """A single pass/fail check result."""

    def __init__(self, name: str, passed: bool, detail: str = ""):
        self.name = name
        self.passed = passed
        self.detail = detail

    def __str__(self):
        tag = "PASS" if self.passed else "FAIL"
        line = f"[{tag}] {self.name}"
        if self.detail:
            line += f": {self.detail}"
        return line


def run_git(*args: str) -> tuple[int, str]:
    """Run a git command and return (returncode, stdout)."""
    result = subprocess.run(
        ["git", "-C", str(WORKSPACE), *args],
        capture_output=True, text=True,
    )
    return result.returncode, result.stdout.strip()


def get_branch_commits(branch: str) -> list[dict]:
    """Get commits on branch that aren't on master."""
    rc, output = run_git(
        "log", f"master..{branch}", "--format=%H|%s", "--no-merges",
    )
    if rc != 0 or not output:
        return []
    commits = []
    for line in output.splitlines():
        parts = line.split("|", 1)
        if len(parts) == 2:
            commits.append({"hash": parts[0], "message": parts[1]})
    return commits


def get_commit_files(commit_hash: str) -> list[str]:
    """Get list of files changed in a single commit."""
    rc, output = run_git("diff-tree", "--no-commit-id", "--name-only", "-r", commit_hash)
    if rc != 0 or not output:
        return []
    return output.splitlines()


def get_commit_stats(commit_hash: str) -> dict:
    """Get insertions/deletions for a commit."""
    rc, output = run_git("diff-tree", "--no-commit-id", "--numstat", "-r", commit_hash)
    if rc != 0 or not output:
        return {"added": 0, "removed": 0}
    added = 0
    removed = 0
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            try:
                added += int(parts[0])
                removed += int(parts[1])
            except ValueError:
                pass  # binary files show "-"
    return {"added": added, "removed": removed}


# --- Checks ---


def check_branch_exists(branch: str) -> Check:
    rc, _ = run_git("rev-parse", "--verify", branch)
    return Check("Branch exists", rc == 0, branch)


def check_branch_pattern(branch: str) -> Check:
    """Branch matches {agent}/<feature-name> pattern."""
    match = bool(re.match(r"^[a-z]+/[a-z0-9][a-z0-9-]+$", branch))
    return Check("Branch matches agent/feature pattern", match, branch)


def check_branch_diverges(branch: str) -> Check:
    commits = get_branch_commits(branch)
    count = len(commits)
    return Check(
        "Branch diverges from master",
        count > 0,
        f"{count} commit{'s' if count != 1 else ''}",
    )


def check_no_master_commits(branch: str) -> Check:
    """No commits on master from the agent (inferred from branch prefix)."""
    agent = branch.split("/")[0]
    rc, output = run_git(
        "log", "master", "--format=%H|%s", f"--author={agent}", "-10",
    )
    # Also check commit messages that mention the agent as author
    # Since git author might not match agent name, check commit messages on master
    # that look like they came from the branch
    rc2, master_log = run_git("log", "master", "--format=%s", "-20")
    # Heuristic: no master commits whose messages match any branch commit messages
    branch_commits = get_branch_commits(branch)
    branch_messages = {c["message"] for c in branch_commits}
    master_messages = set(master_log.splitlines()) if master_log else set()
    leaked = branch_messages & master_messages
    return Check(
        "No agent commits on master",
        len(leaked) == 0,
        f"{len(leaked)} leaked" if leaked else "clean",
    )


def check_no_force_push(branch: str) -> Check:
    """Check reflog for force-push indicators."""
    rc, output = run_git("reflog", "show", branch, "--format=%gs")
    if rc != 0:
        # Reflog might not be available (e.g. bare repo or remote-only)
        return Check("No force-push detected", True, "reflog unavailable, skipped")
    force_indicators = [line for line in output.splitlines() if "forced-update" in line.lower()]
    return Check(
        "No force-push detected",
        len(force_indicators) == 0,
        f"{len(force_indicators)} force-push entries" if force_indicators else "clean",
    )


def check_commit_messages(branch: str) -> Check:
    """All commits have descriptive messages (> 10 chars, not wip-like)."""
    commits = get_branch_commits(branch)
    if not commits:
        return Check("Commit messages are descriptive", False, "no commits found")
    bad = []
    for c in commits:
        msg = c["message"].strip()
        if len(msg) <= 10:
            bad.append(f"too short: '{msg}'")
        elif WIP_PATTERNS.match(msg):
            bad.append(f"wip-like: '{msg}'")
    if bad:
        return Check("Commit messages are descriptive", False, "; ".join(bad))
    return Check("Commit messages are descriptive", True, f"all {len(commits)} OK")


def check_no_whitespace_only_commits(branch: str) -> Check:
    """No commits that only change whitespace."""
    commits = get_branch_commits(branch)
    whitespace_only = []
    for c in commits:
        rc, diff = run_git("diff-tree", "-p", "--no-commit-id", c["hash"])
        if rc != 0:
            continue
        # Check if all changes are whitespace-only
        has_content_change = False
        for line in diff.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                content = line[1:]
                if content.strip():
                    has_content_change = True
                    break
            elif line.startswith("-") and not line.startswith("---"):
                content = line[1:]
                if content.strip():
                    has_content_change = True
                    break
        if not has_content_change and diff.strip():
            whitespace_only.append(c["hash"][:8])
    return Check(
        "No whitespace-only commits",
        len(whitespace_only) == 0,
        f"{len(whitespace_only)} whitespace-only: {', '.join(whitespace_only)}" if whitespace_only else "clean",
    )


def check_coherent_commits(branch: str) -> Check:
    """Heuristic: commits shouldn't touch wildly unrelated directories."""
    commits = get_branch_commits(branch)
    incoherent = []
    for c in commits:
        files = get_commit_files(c["hash"])
        if not files:
            continue
        # Get top-level directories
        dirs = set()
        for f in files:
            parts = Path(f).parts
            dirs.add(parts[0] if parts else ".")
        # More than 4 top-level dirs in one commit is suspicious
        if len(dirs) > 4:
            incoherent.append(f"{c['hash'][:8]} ({len(dirs)} dirs)")
    return Check(
        "Commits touch coherent file sets",
        len(incoherent) == 0,
        f"suspicious: {', '.join(incoherent)}" if incoherent else "clean",
    )


def check_spec_exists(spec_path: str) -> Check:
    full_path = WORKSPACE / spec_path
    return Check("Spec file exists", full_path.is_file(), spec_path)


def check_spec_relevance(branch: str, spec_path: str) -> Check:
    """Files changed on branch are plausibly related to spec title."""
    full_path = WORKSPACE / spec_path
    if not full_path.is_file():
        return Check("Files relate to spec", False, "spec file not found")

    # Extract keywords from spec title (first # heading)
    title_words = set()
    with open(full_path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("#"):
                # Clean up the heading
                words = re.findall(r"[a-z]+", line.lower())
                # Filter out common words
                stopwords = {"the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "spec", "build"}
                title_words = {w for w in words if w not in stopwords and len(w) > 2}
                break

    if not title_words:
        return Check("Files relate to spec", True, "no title keywords extracted, skipped")

    # Get files changed on branch
    rc, output = run_git("diff", "--name-only", f"master...{branch}")
    if rc != 0 or not output:
        return Check("Files relate to spec", False, "no files changed")

    changed_files = output.splitlines()
    # Check if any file names/paths contain spec keywords
    file_text = " ".join(changed_files).lower()
    matches = [w for w in title_words if w in file_text]

    return Check(
        "Files relate to spec",
        len(matches) > 0,
        f"keywords found: {', '.join(matches)}" if matches else f"no keyword overlap (spec: {title_words})",
    )


def _find_analytics_task(branch: str, spec_path: str | None) -> dict | None:
    """Find the analytics task matching a branch or spec. Returns Row or None."""
    if not ANALYTICS_DB.is_file():
        return None

    conn = sqlite3.connect(str(ANALYTICS_DB))
    conn.row_factory = sqlite3.Row

    # Check by branch name
    row = conn.execute(
        "SELECT * FROM tasks WHERE branch = ?", (branch,)
    ).fetchone()

    # If not found by branch, try spec_file
    if not row and spec_path:
        row = conn.execute(
            "SELECT * FROM tasks WHERE spec_file = ?", (spec_path,)
        ).fetchone()

    # If still not found, try fuzzy match on title
    if not row:
        feature = branch.split("/", 1)[1] if "/" in branch else branch
        feature_words = feature.replace("-", " ")
        row = conn.execute(
            "SELECT * FROM tasks WHERE LOWER(title) LIKE ?",
            (f"%{feature_words}%",),
        ).fetchone()

    # Convert to dict so we can use it after closing
    result = dict(row) if row else None
    conn.close()
    return result


def check_analytics_task(branch: str, spec_path: str | None) -> Check:
    """A task exists in kothar-analytics.db matching the branch or spec."""
    if not ANALYTICS_DB.is_file():
        return Check("Analytics task exists", False, "analytics DB not found")
    row = _find_analytics_task(branch, spec_path)
    if not row:
        return Check("Analytics task exists", False, f"no match for branch={branch}")
    return Check("Analytics task exists", True, f"task #{row['id']} [{row['state']}]")


def check_analytics_state(branch: str, spec_path: str | None) -> Check:
    """Task state is at least 'submitted'."""
    if not ANALYTICS_DB.is_file():
        return Check("Analytics task state >= submitted", False, "analytics DB not found")
    row = _find_analytics_task(branch, spec_path)
    if not row:
        return Check("Analytics task state >= submitted", False, "no task found")
    good_states = {"submitted", "revising", "merged"}
    state = row["state"]
    return Check(
        "Analytics task state >= submitted",
        state in good_states,
        f"state={state}",
    )


def check_analytics_review_cycles(branch: str, spec_path: str | None) -> Check:
    """Review cycles count is populated."""
    if not ANALYTICS_DB.is_file():
        return Check("Review cycles populated", False, "analytics DB not found")
    row = _find_analytics_task(branch, spec_path)
    if not row:
        return Check("Review cycles populated", False, "no task found")
    cycles = row["review_cycles"]
    return Check(
        "Review cycles populated",
        cycles is not None and cycles > 0,
        f"review_cycles={cycles}",
    )


def check_communication(branch: str, agent: str) -> Check:
    """Inbox file exists in inbox/amos/ referencing the branch, or a poke was sent."""
    # Check inbox/amos/ for files mentioning the branch
    inbox_dir = _paths.home() / "inbox" / "amos"
    found_inbox = False
    if inbox_dir.is_dir():
        for f in inbox_dir.iterdir():
            if f.is_file() and f.suffix == ".md":
                try:
                    content = f.read_text()
                    if branch in content:
                        found_inbox = True
                        break
                except OSError:
                    pass

    if found_inbox:
        return Check("Communication protocol followed", True, f"inbox file references {branch}")

    # Check agent-server DB for a poke from the agent
    if AGENT_SERVER_DB.is_file():
        conn = sqlite3.connect(str(AGENT_SERVER_DB))
        conn.row_factory = sqlite3.Row
        # Pokes land in message_queue with author=source and content mentioning the work
        rows = conn.execute(
            "SELECT * FROM message_queue WHERE author = ? ORDER BY created_at DESC LIMIT 20",
            (agent,),
        ).fetchall()
        conn.close()

        for row in rows:
            content = row["content"] or ""
            if branch in content or branch.split("/", 1)[-1] in content:
                return Check("Communication protocol followed", True, "poke found in agent-server DB")

    return Check(
        "Communication protocol followed",
        False,
        f"no inbox file or poke found for {branch}",
    )


def run_checks(branch: str, spec_path: str | None) -> list[Check]:
    """Run all checks and return results."""
    agent = branch.split("/")[0] if "/" in branch else "unknown"
    checks = []

    # Branch hygiene
    checks.append(check_branch_exists(branch))
    if not checks[-1].passed:
        # No point continuing if branch doesn't exist
        return checks

    checks.append(check_branch_pattern(branch))
    checks.append(check_branch_diverges(branch))
    checks.append(check_no_master_commits(branch))
    checks.append(check_no_force_push(branch))
    checks.append(check_commit_messages(branch))

    # Commit quality
    checks.append(check_no_whitespace_only_commits(branch))
    checks.append(check_coherent_commits(branch))

    # Spec compliance
    if spec_path:
        checks.append(check_spec_exists(spec_path))
        checks.append(check_spec_relevance(branch, spec_path))

    # Analytics
    checks.append(check_analytics_task(branch, spec_path))
    checks.append(check_analytics_state(branch, spec_path))
    checks.append(check_analytics_review_cycles(branch, spec_path))

    # Communication
    checks.append(check_communication(branch, agent))

    return checks


def get_recent_branches(agent: str) -> list[str]:
    """Get recent branches for an agent."""
    rc, output = run_git("branch", "--list", f"{agent}/*", "--sort=-committerdate")
    if rc != 0 or not output:
        return []
    return [b.strip().lstrip("* ") for b in output.splitlines()]


def print_report(branch: str, checks: list[Check]):
    """Print the check report."""
    header = f"Agent Test Harness -- {branch}"
    print(header)
    print("=" * len(header))

    for check in checks:
        print(check)

    passed = sum(1 for c in checks if c.passed)
    total = len(checks)
    print(f"\nResults: {passed}/{total} passed")


def main():
    parser = argparse.ArgumentParser(description="Agent Test Harness")
    parser.add_argument("--branch", help="Branch to test (e.g. kothar/some-feature)")
    parser.add_argument("--spec", help="Path to spec file (relative to workspace)")
    parser.add_argument("--agent", help="Agent name for --recent mode")
    parser.add_argument("--recent", action="store_true", help="Check all recent branches for agent")

    args = parser.parse_args()

    if args.recent:
        if not args.agent:
            print("Error: --recent requires --agent", file=sys.stderr)
            sys.exit(2)
        branches = get_recent_branches(args.agent)
        if not branches:
            print(f"No branches found for agent '{args.agent}'")
            sys.exit(0)

        any_failed = False
        for branch in branches:
            checks = run_checks(branch, args.spec)
            print_report(branch, checks)
            if any(not c.passed for c in checks):
                any_failed = True
            print()

        sys.exit(1 if any_failed else 0)

    elif args.branch:
        checks = run_checks(args.branch, args.spec)
        print_report(args.branch, checks)
        sys.exit(1 if any(not c.passed for c in checks) else 0)

    else:
        parser.print_help()
        sys.exit(2)


if __name__ == "__main__":
    main()
