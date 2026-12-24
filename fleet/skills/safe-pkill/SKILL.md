---
name: safe-pkill
description: "Kill processes by pattern with bin/safe-pkill.sh, which spares its own shell and claude; -n is a dry run. Use whenever asked to pkill or kill by name."
---

# safe-pkill

```bash
bin/safe-pkill.sh 'build2.py'          # signal TERM
bin/safe-pkill.sh -9 'next-server'     # signal KILL
bin/safe-pkill.sh -n 'foo.py'          # dry run: list what would be killed
```

## Why this exists

`pkill -f build2.py` run from a Bash tool call whose own command line
contained the string "build2.py" matched the calling shell and killed it
mid-command — the heredoc that was supposed to run next never ran, and the
call came back as a bare, unexplained "exit code 144" (2026-07-31). Any
wrapper, agent harness, or `bash -c "... pkill -f X ..."` is a candidate
victim of its own pattern.

## What it actually does

Walks up from itself to PID 1 and refuses to signal anything in its own
ancestry, plus every `claude --` and `amos_supervisor.py` process on the
box (the harness processes whose death ends *some* session, not
necessarily this one).

## Scope: only your own processes

By default it signals only descendants of your own claude session whose cwd is
inside yours; anything else that matches is printed as `spared (not yours)`.
A broad pattern such as `pytest -q` also matches a parallel reviewer's run.
Kill your own runs by PID (`$!`) where possible;
`--any` overrides, for a deliberate sweep only, after a `-n` dry run.

## Traps

- **It protects the CALLER'S OWN ancestry, not every shell on the box.**
  A leftover `bash -c` from an *earlier, unrelated* tool call whose command
  line happens to contain the pattern is NOT protected and will be killed
  if it matches — sibling shells, other agents' sessions, and any genuinely
  matching unrelated process are all still fair game. Run `-n` (dry run)
  first whenever the pattern is at all common.
- **Not a substitute for a port-scoped kill.** `safe-pkill.sh -f
  next-server` still matches a live production server and
  will take it down. Use `fuser -k <port>/tcp` for anything you mean to scope
  by port, always.
- **Exit codes are meaningful, not just 0/1.** No match → exit 1 (not 0 —
  don't read "killed nothing" as "done" if you're branching on success).
  Missing pattern argument → exit 2. A caller that only checks
  `$? -eq 0` will misclassify a no-op as a failure.
- `--selftest` is the negative control proving the refusal actually works —
  run it after ever touching this script's protection logic.
