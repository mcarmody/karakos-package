---
name: self-mod-governance
description: "Nine-step review gate for self_mod_install, register and rollback. Use before any self_mod call, however small."
---

# self-mod-governance — gate self_mod_* calls, don't just call them

Adapted from an outside self-improvement workflow. This skill is a
snapshot, not a live sync, and keeps the flat 9-step
shape on purpose: see Scope below for why tiering doesn't apply here.

This is deliberately the minimum version, not a
heavier process. The human-approval step goes through the real approval
mechanism and the adversarial checklist is named explicitly, but
**don't build tooling around it, just follow the
steps.** No hook, no wrapper script, no new enforcement layer. The
mechanical enforcement already exists inside `lib/self_mod.py` —
`_is_protected_path` and the budget ceiling — cite those, don't duplicate
them.

`self_mod_install` / `self_mod_register` / `self_mod_rollback` already have
their own guardrails (protected-path checks, a budget ceiling, an audit
log). This skill is the missing procedure around them, not a replacement
for those checks.

## Scope

The four `mcp__self-mod-tools__*` tools (backed by `lib/self_mod.py`)
install/uninstall a package (npm, pip, apt — `self_mod_install`) or
register/unregister an MCP server (`self_mod_register`), plus a rollback
(`self_mod_rollback`) and an audit/budget query (`self_mod_status`). They do
not modify this codebase's own source — there's no design spec, no PR, no
CI pipeline on the other end of a call. That's why this stays a flat
9-step gate rather than adopting a tiered workflow: there is
exactly one size of change these tools can make, and Step 2 below already
forces it small (one package or one server per call).

## When to use

Before calling `self_mod_install`, `self_mod_register`, or
`self_mod_rollback` — not after. If the call already happened, the gate
didn't do its job; use `self_mod_status(query="recent")` to see what
happened, and `self_mod_rollback` if it needs undoing.

## The nine steps

1. **Design.** State what you're installing/registering and why in one or
   two sentences — this is the `justification` argument the tool call
   itself requires (`self_mod_install` and `self_mod_register` both make it
   mandatory). Write it before you decide the rest, not after as a
   formality. Fill in `context` too (optional on both tools, e.g. "calendar
   sync", "API parsing") — it's what shows up later in
   `self_mod_status(query="search")`.

2. **Modular.** One package or one MCP server per call. Don't bundle two
   unrelated installs into one justification because it's convenient — a
   single reversible action per `self_mod_rollback(operation_id, ...)` call
   is the whole point of the audit log being append-only.

3. **Self-review.** Re-read the justification against the actual need —
   would a stranger reading only this line agree it's necessary? For a
   `register`, check that the `command` / `args` / `env` you're about to
   pass actually match what the server needs — nothing extra riding along
   in `env`.

4. **Adversarial critique.** Name the failure mode before it happens, not
   after. Check specifically against the three named modes below, then ask
   generically: what does this package/server do if it's malicious, broken,
   or abandoned? Does it need network access, filesystem access, secrets?
   If you can't answer, that's the finding — it doesn't clear the step.

   - **Cascading Failures (Apology Cascades).** If this is an MCP server
     that itself calls an external service, what happens when that service
     is down — does the server retry into a loop, or fail once and report
     cleanly?
   - **Poison-Pill Death Spirals.** If a registered server crashes on a bad
     input, does it come back up clean on the next session restart, or does
     the same bad input replay and crash it again every time?
   - **Data Mangling / Session Corruption.** (The source workflow names these as
     two separate checks — kept together here since both apply the same
     way to this household's tools.) Could this package or server touch
     files/state a running agent session depends on (workspace files,
     `inbox/`, `state/`) in a way that corrupts them mid-session, not just
     at install time — and could a transient error from it get
     misinterpreted as something worse (e.g. triggering a session or state
     deletion that wasn't actually warranted)?

5. **Human approval checkpoint.** Anything touching a protected path is
   already refused by `_is_protected_path` in `lib/self_mod.py` — that's
   mechanical, not this skill's job. For everything else: if the
   install/register is an obvious, narrow, already-authorized case (a
   scoped package add the principal would clearly wave through — this matches the
   standing "Scoped package installs (`npm install <pkg>`) are fine"
   carve-out elsewhere in this workspace's CLAUDE.md), proceed without
   asking. Otherwise, route the ask through the household's real approval
   mechanism, `mcp__amos-tools__approval_request` — `type="plan"` or
   `type="confirm"`, `content` = the Step 1 justification plus whatever
   Step 4 turned up — rather than inventing a new approval channel. It
   posts to Discord and blocks up to an hour waiting on the principal's reaction: a
   timeout with no response is a "no," not a green light to proceed anyway.

6. **Refinement.** If Step 4 found something, narrow the ask before calling
   the tool — pin a version, keep `self_mod_install`'s `action` scoped to
   just `install` (don't pair it with an unrelated `uninstall` in the same
   turn), drop an `env` var a `register` call doesn't actually need.

7. **Test.** After the tool call returns, verify the thing actually works —
   import the package, or exercise the new MCP server's tools via
   `ToolSearch` / a live call — before moving on. A successful
   `self_mod_install` / `self_mod_register` return is not the same as a
   working install: registering a server only takes effect "on next session
   restart" per the tool's own description, and that restart-and-recheck is
   part of the test, not optional. **Scope this to the host the call ran
   on — it is not a full build/typecheck.** This workspace's standing rule
   (AGENTS.md, "Tests: scoped only, never a full build") blocks
   `npm ci` / bare `install` / `tsc --noEmit` / `next build`-class commands
   via `block_heavy_build.py` on every agent except the desktop-resident
   `amos*` shards and `amos-deck` — but a single scoped
   `self_mod_install <pkg>` is explicitly carved out as fine everywhere
   under that same rule. Don't read this step as license to run a full
   install/build as your proof it worked; a scoped install plus an import
   check is the right-sized test, and heavy verification work still routes
   to the desktop per the offload path in `docs/desktop-build-offload.md`
   if it's ever actually needed.

8. **Pre-commit verification.** If the change touches anything checked into
   git (an MCP server entry written into `.mcp.json`, a requirements pin),
   diff that specific file before committing — not a blanket `git add -A`
   (this tree carries a lot of unrelated untracked scratch files at any
   given time; see this workspace's own git-commit conventions).

9. **Deploy.** Commit and push per the household's normal git rules — no
   separate CI/CD path exists for self_mod changes, unlike the source workflow's
   Watchtower-based auto-deploy. **A self_mod call takes effect immediately
   on the host it ran on, not on merge** — the git commit is bookkeeping
   for anything the call wrote to a tracked file, not the thing that makes
   the change live.

## Rollback

If a call turns out wrong, `self_mod_rollback(operation_id, justification)`
— cite the operation id from `self_mod_status(query="recent")` or
`query="search"`, and state in the justification what went wrong, not just
that you're reverting. Only reversible operations with a recorded rollback
command can actually be rolled back; check that before promising a rollback
in an approval request.

## Smoke test

Read-only, mutates nothing:

```
self_mod_status(query="budget")
```

Confirms the tool is reachable and shows remaining capacity before you plan
any install/register call. `self_mod_status(query="managers")` is a second
read-only check worth running before Step 1 if you're unsure which package
managers are actually available on the current host.

## Safety / gates

- **Mutations are `self_mod_install` / `self_mod_register` (install,
  uninstall, register, unregister) and `self_mod_rollback` only**, each
  gated by the steps above. No hand-editing `.mcp.json` or a requirements
  file to route around the tool.
- **Never skip Step 4 for something that "obviously" doesn't need it.** The
  three named failure modes are cheap to check and are exactly the
  categories the source workflow's incident history flagged.
- **Step 5 is not optional for anything outside the standing carve-out.**
  Don't lean on the budget ceiling in `lib/self_mod.py` as the only brake —
  that's a resource limit, not a judgment call, and it says nothing about
  whether the thing itself is a good idea.
- **This skill adds no new enforcement.** Per the principal's 2026-09-04 note, don't
  build a hook, a wrapper script, or any other mechanical layer around
  these steps — follow them by hand, same as before. The only mechanical
  parts stay where they already are: `_is_protected_path` and the budget
  ceiling in `lib/self_mod.py`.
