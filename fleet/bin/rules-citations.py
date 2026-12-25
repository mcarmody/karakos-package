#!/usr/bin/env python3
"""rules-citations.py: find citations of CLAUDE.md / AGENTS.md text that the rules file no longer holds.

Prompts, hooks and skills cite the rules file by quoted section name or phrase, for
example CLAUDE.md followed by a quoted section title. When the file is trimmed
(2026-12-12, bdbef378b, AGENTS.md became the one rules file) those citations go
on pointing at text that is gone, and an agent told to "see CLAUDE.md X" finds
nothing. This script lists every such citation in the files that govern behaviour.

A citation resolves when its quoted text (case, whitespace, quote marks and
trailing punctuation normalised; an ellipsis splits it into pieces that must all
appear) is found anywhere in AGENTS.md. A dangling one is reported with a hint
when the text now lives in agents/HOUSE_STYLE.md or docs/claude-md-history.md.

Usage:
  rules-citations.py            report dangling citations, exit 1 if any
  rules-citations.py --all      also list the resolved ones
  rules-citations.py --json     machine-readable output
Read-only. Tests: tests/test_rules_citations.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

WS = Path(os.path.abspath(__file__)).parents[1]
if WS.name == "core":  # run through the core/ link
    WS = WS.parent

# Files that govern behaviour. Tests, archives, drafts, reports and specs are left out:
# they quote history on purpose.
SCAN_GLOBS = [
    "agents/*.md",
    "projects/pty-supervisor/agents/*/SYSTEM_PROMPT.md",
    "projects/pty-supervisor/hooks/*.py",
    ".claude/commands/*.md",
    "docs/*-channel-context.md",   # channel-session context, loaded via data/shards.json
    "bin/prompts/*.md",
    "core/skills/**/*.md",
    "core/skills/**/*.py",
    "core/skills/**/*.sh",
    "core/bin/*",
    "core/lib/**/*.py",
    "core/mcp/*.py",
    "core/services/**/*.py",
]

CITE_RE = re.compile(
    r"(?:CLAUDE|AGENTS)\.md(?:'s)?,?\s*\(?\s*(?:section\s+)?[\"“*]([A-Za-z][^\"”*\n]{3,100})[\"”*]"
)
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-"})


def norm(text: str) -> str:
    text = text.translate(_QUOTES).lower()
    text = re.sub(r"[`*_]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def pieces(quote: str) -> list[str]:
    parts = re.split(r"\.\.\.|…", quote)
    out = [norm(p).strip(" .,:;!?\"'") for p in parts]
    return [p for p in out if len(p) >= 3]


def found_in(quote: str, haystack_norm: str) -> bool:
    ps = pieces(quote)
    return bool(ps) and all(p in haystack_norm for p in ps)


def scan_files(ws: Path) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for g in SCAN_GLOBS:
        for p in sorted(ws.glob(g)):
            if not p.is_file() or p.name.startswith("test_") or "/tests/" in str(p):
                continue
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            out.append(p)
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def check(ws: Path) -> list[dict]:
    rules = norm(_read(ws / "AGENTS.md"))
    house = norm(_read(ws / "agents" / "HOUSE_STYLE.md"))
    history = norm(_read(ws / "docs" / "claude-md-history.md"))
    results = []
    for path in scan_files(ws):
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            for m in CITE_RE.finditer(line):
                quote = m.group(1).strip()
                ok = found_in(quote, rules)
                hint = None
                if not ok:
                    if found_in(quote, house):
                        hint = "now in agents/HOUSE_STYLE.md"
                    elif found_in(quote, history):
                        hint = "only in docs/claude-md-history.md (does not govern)"
                results.append({
                    "file": str(path.relative_to(ws)),
                    "line": lineno,
                    "quote": quote,
                    "resolved": ok,
                    "hint": hint,
                })
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="list resolved citations too")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--workspace", type=Path, default=WS)
    a = ap.parse_args(argv)
    res = check(a.workspace)
    dangling = [r for r in res if not r["resolved"]]
    shown = res if a.all else dangling
    if a.json:
        print(json.dumps(shown, indent=1))
    else:
        for r in shown:
            tag = "ok      " if r["resolved"] else "DANGLING"
            hint = f"  ({r['hint']})" if r["hint"] else ""
            print(f"{tag} {r['file']}:{r['line']}  \"{r['quote']}\"{hint}")
        print(f"{len(res)} citations, {len(dangling)} dangling")
    return 1 if dangling else 0


if __name__ == "__main__":
    sys.exit(main())
