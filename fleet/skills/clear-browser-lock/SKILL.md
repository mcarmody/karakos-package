---
name: clear-browser-lock
description: "Kill processes holding a stuck Playwright-MCP browser profile and clear its locks. Use when a browser call fails with Browser is already in use."
---

# clear-browser-lock

```bash
bin/clear-browser-lock.sh              # clear every mcp-chromium-* profile
bin/clear-browser-lock.sh <substring>  # only profiles matching substring
bin/clear-browser-lock.sh --dry-run    # show what would be killed
bin/clear-browser-lock.sh --stale-only # remove orphaned lock files, never kill
```

## Why the obvious fixes don't work

`safe-pkill.sh chromium` correctly refuses — a Chromium process pattern is
exactly the kind of thing that can appear in an ancestor's command line, and
"chromium" is too broad a pattern to trust blind. This script instead kills
only processes whose command line names the specific *profile directory*
(never the bare word "chromium", never anything in its own ancestry), then
clears the stale singleton lock files.

Liveness is checked two ways, either one is enough to leave a profile alone:
a process with `--user-data-dir=<profile>` in its command line, and the PID
encoded in the `SingletonLock` symlink target (`<hostname>-<pid>`) — the
latter survives even if the cmdline match is somehow missed.

## Traps

- **`--stale-only` is the mode a PreToolUse hook already runs automatically**
  before every `mcp__playwright__browser_*` call — it has no kill path at
  all, only unlinks lock files nothing owns, and no-ops whole on any
  profile with a live process holding it. You don't need to invoke this
  mode by hand in the normal case; reach for the plain or `--dry-run` form
  when a Playwright call is actively failing with the "already in use"
  error and the automatic pass didn't clear it (meaning a process is
  genuinely still holding the profile).
- Run `--dry-run` first if you're not sure whether the profile is actually
  orphaned vs. held by a session you still care about.
