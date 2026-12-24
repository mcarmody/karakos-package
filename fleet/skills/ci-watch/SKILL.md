---
name: ci-watch
description: "Watch CI for one pushed commit and report the real tsc, eslint or vitest errors. Use after a push when asked to watch CI or say why it is red."
---

# ci-watch

`scripts/ci-watch.sh <repo-path> [--sha <sha>] [--summary] [--last-failed] [--timeout N]`

```bash
skills/ci-watch/scripts/ci-watch.sh repos/my-repo              # watch the run for HEAD
skills/ci-watch/scripts/ci-watch.sh repos/my-repo --summary    # + error counts by file
skills/ci-watch/scripts/ci-watch.sh repos/my-repo --last-failed  # parse the newest red run, no waiting
```

Exit: `0` green, `1` red, `2` setup problem, `124` no run for that SHA appeared.

**Give the Bash call room.** `gh run watch` blocks until the run finishes, which
is minutes, and the Bash tool's default ceiling is 120s — so call it with an
explicit `timeout` of about `300000`, or run it detached and read the log. A
bare call SIGTERMs mid-watch and tells you nothing.

**A failure that is not "no run appeared" now says so** (2026-08-28). Until
tonight this script's run-resolution poll never ran at all: its default
`--timeout` was 180, `bin/wait-for.sh` refuses anything over its 110s harness
cap in about seven milliseconds unless `--long` is passed, and the call
swallowed the poller's stderr — so the refusal surfaced as *"no run for <sha>
appeared within 180s"*, which is the one message guaranteed to send you off
checking the push, the branch and the workflow file. The race fix this script
exists for was therefore not running. Three changes: resolve once directly
before polling (an already-listed run answers in one API call), pass `--long`,
default `--timeout` to 100 so a plain call works without a raised ceiling, and
keep the poller's stderr — a non-124 failure now prints as *"the poller failed
— this is NOT 'no run appeared'"*.

## Use it for

Every post-push CI check. `git push && skills/ci-watch/scripts/ci-watch.sh <repo>` is the
whole idiom — do not hand-write a `gh run list --limit 1 | xargs gh run watch` pipeline,
and do not hand-write a grep to pull errors out of `--log-failed`.

## Why — two failures it closes

**It attaches to the right run.** The idiom this replaces was:

```bash
gh run list --limit 1 --json databaseId --jq '.[0].databaseId' | xargs -I{} gh run watch {}
```

`--limit 1` immediately after a push returns whatever run is newest *at that instant*,
which is frequently the **previous** run — GitHub takes seconds to register the new one.
The observed workaround was a hand-picked delay guessed differently every time (`sleep 1`,
`sleep 2`, `sleep 5`, `sleep 25`). On 2026-08-01, 28 of 29 such calls were one race away
from watching the prior run go green and reporting a red commit as passing.
`feedback_deployability_gate` — the CI build is the real typecheck — is only worth
anything if you are looking at the build for *your* commit. This resolves the run by
`headSha` and polls (via `bin/wait-for.sh`, so no blocked foreground sleep) until a run
for that exact commit exists.

**It parses the log once.** The same question — "what broke" — was answered with six
different throwaway extraction pipelines in a single night, none of them reused. The
parser here handles all three CI failure shapes, written against real log output:

- **tsc** → `src/foo.ts(12,5): TS2322: message`
- **eslint** → `src/foo.tsx:291:3  react-hooks/exhaustive-deps` (tracks the bare filename
  line that precedes each error block)
- **vitest** → `src/foo.test.ts  suite > case`

Results are deduped and sorted. `--summary` adds the counts-by-file rollup. If nothing
matches a known shape it says so and lists the failing steps rather than printing
nothing — it never claims a clean parse it did not get.

## Notes

- GitHub log lines carry a `job<TAB>step<TAB>timestamp` prefix and `##[error]` markers;
  the parser strips both. Any hand-rolled grep that forgets this matches the timestamp
  instead of the path, which is what half the throwaway pipelines were fighting.
- `gh run watch` blocks until the run finishes — that is a genuine wait, not a poll loop.
- This reports CI. It does not fix anything and does not push.
