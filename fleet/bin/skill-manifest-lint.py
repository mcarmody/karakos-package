#!/usr/bin/env python3
"""Lint the skills/ library for manifest drift.

Wired into bin/cc-internal-health-check.sh (step 7c). Exit 0 = clean.

WHAT THIS DOES NOT DO, and why: it does not flag every skills/ subdirectory
that lacks a SKILL.md. As of 2026-08-11 there are 28 such directories and all
28 are correct: they are `scripts/`-only implementation dirs backing MCP
tools, a shared Python lib
(_viz_common), and a holding dir (deprecated). None contains prose. A lint
that reported 28 permanent failures would be muted inside a week, which is
how this health check previously ended up posting false "missing cron job"
alerts daily until 2026-05-21. So the rule is shaped to fire only on drift:

  1. A dir WITH a SKILL.md must have parseable frontmatter carrying `name`
     and `description`, and `name` must equal the directory name. This is
     what actually rots. The file is edited, the dir is renamed, and the skill
     silently stops resolving.
  2. A dir WITHOUT a SKILL.md must look like an implementation dir: no
     top-level instructional markdown. A dir that grows a README.md or
     GUIDE.md full of prose but never a SKILL.md is a skill someone forgot
     to declare, and that IS drift.

This deliberately does NOT correlate skills/ against .claude/commands/. An
earlier draft treated every commands/*.md as a shim into a same-named skill
dir and reported 15 failures; that relationship does not exist. The command
files are standalone slash commands carrying their own prose (/git-status is
five lines of instruction, not a pointer). Only two names collide, by
coincidence. Whether to GENERATE shims for the library is an open decision,
and it is not something this lint can measure.
"""

import os
import re
import sys

from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = str(_paths.home())
SKILLS = os.path.join(WORKSPACE, "skills")
COMMANDS = os.path.join(WORKSPACE, ".claude", "commands")

# Top-level markdown filenames that are support docs, not a skill body.
SUPPORT_MD = {"SYSTEM_PROMPT.md", "SOURCES.md", "NOTES.md", "TODO.md", "CHANGELOG.md"}


def parse_frontmatter(path):
    """Return (dict, error). Frontmatter is the leading --- delimited block."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return None, f"unreadable: {exc}"

    if not text.startswith("---"):
        return None, "no frontmatter block (file does not start with ---)"

    # Split on the closing delimiter: a --- alone on its own line.
    match = re.match(r"^---\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", text, re.DOTALL)
    if not match:
        return None, "frontmatter block is not closed by a --- line"

    fields = {}
    key = None
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        # Continuation of a folded value.
        if line[:1] in (" ", "\t") and key:
            fields[key] += " " + line.strip()
            continue
        kv = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not kv:
            return None, f"unparseable frontmatter line: {line.strip()!r}"
        key = kv.group(1)
        fields[key] = kv.group(2).strip()
    return fields, None


def selftest():
    """Prove the lint can FAIL, on each rule it claims to enforce.

    A gate nobody has watched fail is a gate nobody knows still works. This one
    shipped without a negative control on 2026-08-11 and `verify-gates.sh`
    caught it the next morning -- correctly, because every green it had printed
    until then was unproven.

    So each case below builds a skills/ tree in a temporary directory that is
    wrong in exactly one way, points the lint at it, and asserts it says so. The
    last case is the one that matters most: a tree with nothing wrong must come
    back clean, or a lint that simply always fails would pass every case above.
    """
    import shutil
    import tempfile

    global SKILLS, COMMANDS
    real_skills, real_commands = SKILLS, COMMANDS
    root = tempfile.mkdtemp(prefix="skill-lint-selftest-")
    failures = []

    def build(tree):
        base = tempfile.mkdtemp(dir=root)
        for relative, body in tree.items():
            path = os.path.join(base, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
        return base

    def run(tree):
        global SKILLS, COMMANDS
        SKILLS = build(tree)
        COMMANDS = os.path.join(SKILLS, "_no_commands")
        return main()

    good = "---\nname: alpha\ndescription: does a thing\n---\n\nBody.\n"

    cases = [
        ("a frontmatter name that does not match its directory",
         {"alpha/SKILL.md": "---\nname: renamed\ndescription: d\n---\n"}, 1),
        ("frontmatter with no description",
         {"alpha/SKILL.md": "---\nname: alpha\n---\n"}, 1),
        ("a SKILL.md with no frontmatter at all",
         {"alpha/SKILL.md": "# alpha\n\nJust prose.\n"}, 1),
        ("an undeclared skill: prose, no SKILL.md",
         {"alpha/GUIDE.md": "# How to do the thing\n"}, 1),
        # The control on the control. Without this, a lint hard-wired to
        # `return 1` would pass every case above and prove nothing.
        ("a tree with nothing wrong",
         {"alpha/SKILL.md": good, "helper/scripts/run.sh": "#!/bin/sh\n"}, 0),
    ]

    try:
        for description, tree, expected in cases:
            got = run(tree)
            verdict = "ok  " if got == expected else "FAIL"
            if got != expected:
                failures.append(description)
            print(f"  {verdict} {description}: expected exit {expected}, got {got}")
    finally:
        SKILLS, COMMANDS = real_skills, real_commands
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print(f"\nFAIL  the lint did not fail on: {'; '.join(failures)}")
        return 1
    print("\nOK    the lint fails on every rule it enforces, and passes a clean tree")
    return 0


def main():
    if not os.path.isdir(SKILLS):
        print(f"FAIL  skills/ not found at {SKILLS}")
        return 1

    failures = []
    declared = []
    implementation = []

    for name in sorted(os.listdir(SKILLS)):
        path = os.path.join(SKILLS, name)
        if not os.path.isdir(path) or name.startswith("."):
            continue

        manifest = os.path.join(path, "SKILL.md")
        if os.path.isfile(manifest):
            declared.append(name)
            fields, err = parse_frontmatter(manifest)
            if err:
                failures.append(f"skills/{name}/SKILL.md: {err}")
                continue
            for required in ("name", "description"):
                if not fields.get(required):
                    failures.append(
                        f"skills/{name}/SKILL.md: frontmatter missing `{required}`"
                    )
            got = fields.get("name")
            if got and got != name:
                failures.append(
                    f"skills/{name}/SKILL.md: frontmatter name is {got!r} but the "
                    f"directory is {name!r}; the skill will not resolve"
                )
        else:
            implementation.append(name)
            # A dir with no SKILL.md but with instructional markdown at its top
            # level is a skill nobody declared.
            stray = [
                f
                for f in os.listdir(path)
                if f.endswith(".md") and f not in SUPPORT_MD
            ]
            if stray:
                failures.append(
                    f"skills/{name}/: no SKILL.md but carries top-level markdown "
                    f"({', '.join(sorted(stray))}); either declare it as a skill or "
                    f"move the prose under scripts/"
                )

    ncommands = 0
    if os.path.isdir(COMMANDS):
        ncommands = len([f for f in os.listdir(COMMANDS) if f.endswith(".md")])

    print(
        f"INFO  {len(declared)} declared skills, {len(implementation)} "
        f"implementation dirs (scripts-only, no SKILL.md expected)"
    )
    print(
        f"INFO  {ncommands} standalone /commands; the skills library is "
        f"read-then-do by convention (skills/README.md)"
    )

    if failures:
        for line in failures:
            print(f"FAIL  {line}")
        print(f"\n{len(failures)} problem(s) found.")
        return 1

    print("OK    skill manifests clean")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
