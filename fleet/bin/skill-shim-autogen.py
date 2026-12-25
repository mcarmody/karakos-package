#!/usr/bin/env python3
"""skill-shim-autogen.py — generate .claude/commands/ shims for skills with
PROVEN demand (someone tried to call them by name) and PROVEN failure (no
shim exists yet).

Mnemosyne friction proposal P-1, 2026-08-26 ("Skill demand should drive shim
generation, not a human noticing"). Wired into bin/cc-internal-health-check.sh
step 7g, right after the skill-manifest lint (step 7c) it depends on.

Why this is narrow on purpose: skills/README.md's standing recommendation is
"shim the ten highest-use skills, leave the rest read-then-do" — 98 declared
skills vs 21 commands is a deliberate context-cost tradeoff, and shimming all
of them would be the wrong fix for the wrong problem. This script does NOT
implement that broader decision (still open, taskboard e3a359db). It only
closes the narrower gap where a specific skill has ALREADY been reached for
by name and failed — evidence-gated, not judgment-gated. The remedy has been
hand-applied three times before this (e.g. patch-notes, release and voice skills),
each only after someone happened to notice the failure.

Logic:
  1. Scan data/friction-log.jsonl for tool_error events on the Skill tool
     whose evidence matches "Unknown skill: <name>".
  2. For each distinct name: skip if skills/<name>/SKILL.md doesn't exist
     (nothing to shim), skip if .claude/commands/<name>.md already exists
     (already shimmed), skip if the skill's frontmatter doesn't parse or its
     name field doesn't match the directory (skill-manifest-lint.py's own
     drift check — an already-broken skill isn't safe to shim blind).
  3. Generate the shim from the ac-promote.md template shape, write it, and
     report what was generated (or "nothing to do" if the friction log has
     no unresolved Unknown-skill demand).

This is read-only against the friction log and skills/ — it only ever WRITES
new files under .claude/commands/, and only for names that pass every check
above. It never overwrites an existing shim.
"""
import json
import os
import re
import sys
from datetime import date

from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = str(_paths.home())
FRICTION_LOG = os.path.join(WORKSPACE, "data", "friction-log.jsonl")
SKILLS = os.path.join(WORKSPACE, "skills")
COMMANDS = os.path.join(WORKSPACE, ".claude", "commands")

UNKNOWN_SKILL_RE = re.compile(r"Unknown skill:\s*([a-zA-Z0-9_-]+)")

SHIM_TEMPLATE = """# /{name} — pointer to skills/{name}

`skills/` is a read-then-do library; the Skill tool cannot invoke it directly.
This command exists only so `Skill({name})` / `/{name}` resolves.

Read `skills/{name}/SKILL.md` in full and follow it. Do not summarize it
first, do not skip steps — treat it as if it were the rest of this file.

(Shim auto-generated {today} per Mnemosyne friction P-1: proven demand —
`Unknown skill: {name}` was hit at least once in the friction log — and
proven failure — the skill exists, is lint-clean, and had no
`.claude/commands/` entry. See `skills/README.md` for the shim-vs-read-then-do
tradeoff this narrowly executes, and `bin/skill-shim-autogen.py` for the
mechanism that generated this file.)
"""


def find_unknown_skill_demand():
    """Return the set of distinct skill names that ever failed with
    'Unknown skill: <name>' in the friction log."""
    names = set()
    if not os.path.exists(FRICTION_LOG):
        return names
    with open(FRICTION_LOG, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("tool") != "Skill":
                continue
            evidence = event.get("evidence", "")
            m = UNKNOWN_SKILL_RE.search(evidence)
            if m:
                names.add(m.group(1))
    return names


def skill_is_lint_clean(name, parse_frontmatter):
    """A skill is safe to shim only if its SKILL.md parses and its name
    field matches the directory — same rule skill-manifest-lint.py enforces.
    An already-drifted skill isn't safe to shim blind."""
    skill_md = os.path.join(SKILLS, name, "SKILL.md")
    if not os.path.isfile(skill_md):
        return False, "no SKILL.md"
    fields, err = parse_frontmatter(skill_md)
    if err:
        return False, f"frontmatter error: {err}"
    if fields.get("name") != name:
        return False, f"frontmatter name {fields.get('name')!r} != directory {name!r}"
    return True, None


def main():
    # bin/skill-manifest-lint.py has a hyphen, so it can't be imported by
    # module name directly — load it by path instead.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "skill_manifest_lint", os.path.join(WORKSPACE, "bin", "skill-manifest-lint.py")
    )
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    parse_frontmatter = lint_mod.parse_frontmatter

    demand = find_unknown_skill_demand()
    if not demand:
        print("skill-shim-autogen: no Unknown-skill demand in friction log — nothing to do")
        return 0

    generated = []
    skipped = []
    today = date.today().isoformat()

    for name in sorted(demand):
        shim_path = os.path.join(COMMANDS, f"{name}.md")
        if os.path.exists(shim_path):
            continue  # already shimmed — the common case, not worth logging

        ok, reason = skill_is_lint_clean(name, parse_frontmatter)
        if not ok:
            skipped.append(f"{name} ({reason})")
            continue

        os.makedirs(COMMANDS, exist_ok=True)
        with open(shim_path, "w", encoding="utf-8") as fh:
            fh.write(SHIM_TEMPLATE.format(name=name, today=today))
        generated.append(name)

    if generated:
        print(f"skill-shim-autogen: generated {len(generated)} shim(s): {', '.join(generated)}")
    if skipped:
        print(f"skill-shim-autogen: skipped {len(skipped)} (not shimmable): {'; '.join(skipped)}")
    if not generated and not skipped:
        print("skill-shim-autogen: all demanded skills already shimmed — nothing to do")

    return 0


if __name__ == "__main__":
    sys.exit(main())
