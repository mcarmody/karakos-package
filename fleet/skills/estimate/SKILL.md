---
name: estimate
description: "Get the calibrated Estimate line (agent time, % of weekly limit) for a spec, issue, row or plan. Use whenever one needs an estimate or someone asks how big a task is."
---

# Estimate

Every spec, issue, taskboard row or plan carries an `**Estimate:**` line (`agents/HOUSE_STYLE.md`, and AMOS_CORE's 2026-09-26 line for issues, builds, rows and proposals). Do not write that line by hand. The author's own sizing is biased; a calibrated baseline from past build actuals plus a fresh-context judgment is the source.

## When to use

Any spec, GitHub issue, taskboard row or plan that needs an `**Estimate:**` line. Every agent.

Run the skill for every spec, not only the ones going to a human. `build_queue add` also fills a missing line from `data/estimates/calibration.json`; that fill is a backstop for specs that skip the skill. It is not a substitute for it.

## Procedure

1. Write the spec to a file. Never put the spec in argv (write it to `/tmp/<name>.md` or similar).
2. Run `bin/estimate.py <file>` from the workspace root. For a build that takes the queue's default route, add `--model gemini-helium-medium`: with no model it estimates on Claude, and Claude and Gemini have separate weekly limits (a Helium build is about 1% of the Gemini limit). This prints the calibrated baseline line and is always available.
3. Launch one subagent (Agent tool, `model: "haiku"`, no worktree) with the contents of `skills/estimate/estimator-prompt.md`, followed by the spec text. Do not pass your own estimate, your guess, or any hint about size. Its value is that it is unbiased by the author.
4. Use the subagent's judgment only to move between buckets or to override the baseline when the spec clearly warrants it (for example, many files named but each a one-line change). Record the reason in the spec body in one sentence. Paste into the spec the line you ended with: the baseline line from step 2, or the overridden line with that reason beside it.
5. Never write an estimate by hand without running steps 1 and 2.
   Once you call the baseline wrong, never send that figure out again. Every spec and post carries your overridden line. A spec without it gets the rejected baseline back from `build_queue add`. A plan split into several builds also states the total, and the per-build lines add up to it.
6. Before saving, read the line against the build plan. The line carries no model parenthetical (no "2 Haiku builds"): `bin/estimate.py` does not know the routing. If you add a note on the mix, it must match the spec exactly, and any build marked `complexity: high` (Sonnet) is named as Sonnet. Re-run the skill when a build changes model or the build count changes.

The line format is `**Estimate:** ~N min agent time · ~N.NN% of the weekly limit`. `lib/estimate_line.py` (`ESTIMATE_RE`) is the gate that checks it.

## Files

- `lib/estimator.py`: calibration, bucketing, `estimate_spec`, `format_line`, `actual_line`.
- `bin/estimate.py`: the CLI for step 2.
- `data/estimates/calibration.json`: generated, refreshed lazily when older than 24 hours. Not committed.
- `data/estimates/actuals.jsonl`: one line per merged build, written by `build_queue.update_status`.
- `data/estimates/2026-10-16-recalibration.md`: why the calibration exists and what it corrected.
