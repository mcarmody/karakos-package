#!/usr/bin/env python3
"""Claims check for posts that state figures (NIENNA N-2026-11-01-070).

A draft is every figure it states: PR/issue refs (#796), commit shas, ISO
dates, M-D dates and bare integers >= 2. Each figure must appear inside a
claim in the sidecar file `<draft>.claims.json`, a JSON list of
{"claim": str, "source": str, "quote": str}. Each source must exist and
contain its quote verbatim (whitespace-normalised).

CLI: post-claims-check.py <draft>   exit 0 clean, 1 problems (one per line),
     2 usage error.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))
import paths as _paths  # noqa: E402

PR_RE = re.compile(r"(?<![\w&])#\d+\b")
# hex only, with at least one digit and one a-f letter, so ordinary words
# made of a-f letters are not read as shas.
SHA_RE = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
ISO_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MD_RE = re.compile(r"(?<![\d-])\d{1,2}-\d{1,2}(?![\d-])")
LIST_RE = re.compile(r"^[ \t]*(\d+)[.)][ \t]", re.MULTILINE)
INT_RE = re.compile(r"\d+")


def _blank(text: str, span: tuple[int, int]) -> str:
    a, b = span
    return text[:a] + " " * (b - a) + text[b:]


def figure_tokens(text: str) -> list[str]:
    """Figure tokens in order of appearance, de-duplicated."""
    found: list[tuple[int, str]] = []
    masked = text
    for rx in (PR_RE, SHA_RE, ISO_RE, MD_RE):
        for m in rx.finditer(masked):
            found.append((m.start(), m.group(0)))
        masked = rx.sub(lambda m: " " * len(m.group(0)), masked)
    # list numbering ("1. item") is not a figure
    for m in LIST_RE.finditer(masked):
        masked = _blank(masked, m.span(1))
    for m in INT_RE.finditer(masked):
        if int(m.group(0)) >= 2:
            found.append((m.start(), m.group(0)))
    found.sort(key=lambda t: t[0])
    seen: list[str] = []
    for _, tok in found:
        if tok not in seen:
            seen.append(tok)
    return seen


def _norm(s: str) -> str:
    return " ".join(s.split())


def check(draft_path, root: Path | None = None) -> list[str]:
    """Return a list of problems; empty means the draft may be posted."""
    draft = Path(draft_path)
    try:
        text = draft.read_text(encoding="utf-8")
    except OSError as e:
        return [f"cannot read draft {draft}: {e}"]

    sidecar = draft.with_name(draft.name + ".claims.json")
    if not sidecar.is_file():
        return [f"no claims sidecar: {sidecar}"]
    try:
        claims = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return [f"claims sidecar unreadable: {sidecar}: {e}"]
    if not isinstance(claims, list):
        return [f"claims sidecar must be a JSON list: {sidecar}"]

    problems: list[str] = []
    entries: list[dict] = []
    for i, c in enumerate(claims):
        if (not isinstance(c, dict)
                or not all(isinstance(c.get(k), str) for k in ("claim", "source", "quote"))):
            problems.append(f"malformed claims entry #{i}: need string claim, source, quote")
        else:
            entries.append(c)

    claim_texts = [c["claim"] for c in entries]
    for tok in figure_tokens(text):
        if not any(tok in ct for ct in claim_texts):
            problems.append(f"unverified figure: {tok}")

    base = root if root is not None else _paths.home()
    for c in entries:
        src = Path(c["source"])
        if not src.is_absolute():
            src = base / src
        try:
            body = src.read_text(encoding="utf-8", errors="replace")
        except OSError:
            problems.append(f"source missing: {c['source']}")
            continue
        if not c["quote"].strip() or _norm(c["quote"]) not in _norm(body):
            problems.append(f"quote not found in {c['source']}: {c['quote'][:60]}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: post-claims-check.py <draft>", file=sys.stderr)
        return 2
    problems = check(argv[0])
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
