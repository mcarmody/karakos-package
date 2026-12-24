---
name: build-preflight
description: "Checks before queueing a build: duplicate PRs and rows, estimate line, routing, revision lines. Use before every build_queue add or build subagent launch."
---

# Build preflight

## Duplicate check (N-2026-10-17-012)

- List the open PRs on the target repo: `gh pr list --repo <owner>/<repo> --state open --json number,title,headRefName,files`.
- List the open `build_queue` rows for it (`build_queue list`, statuses pending, in-flight, review, needs-revision).
- Look for the same title, branch or files. If a PR already covers it and is ours, iterate it with both `existing_pr:` and `existing_branch:` in the spec (one alone starts a fresh PR) and build nothing new. If it belongs to someone else, review or comment on it and build nothing.
- Say which PRs you checked. Name a PR by its live title, from `gh pr view --json title`, not from memory.

## Spec

- `**Estimate:**` line from the `estimate` skill, never by hand.
- A `task:` id; `build_queue add` refuses a second open row for the same repo, target branch and task id.
- Haiku-ready: every design call decided, every file and change named, exact commands and values. Model: Gemini Helium Medium by default (Haiku on the Pi); `complexity: high` with a `complexity_reason:` starting protected-path, security, money, concurrency or haiku-failed selects Sonnet.
- A repo under `repos/` or any nested clone: no worktree isolation; the agent works in a fresh clone under `scratch/`.
- Before a long step from channel work, see `long-jobs` (N-2026-10-13-140).

## Promise

"I'll queue X now" is made in the same message that carries it: run `build_queue add` first and write "Queued as <id>". If it cannot happen this turn, say "I have not queued it" (N-2026-10-19-217).
