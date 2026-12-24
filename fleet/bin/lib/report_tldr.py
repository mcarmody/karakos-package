#!/usr/bin/env python3
"""Print a one-line TL;DR for a markdown research report.

Used by persona_poke in persona-brief-argus.sh. Prints nothing when the report
has no usable summary line; the caller then omits the TL;DR rather than
repeating the report path (a poke once posted a bare heading,
or the path again, as its TL;DR).

Order:
1. A labelled line: "Verdict:", "Bottom line:", "TL;DR:", "Summary:" (bold or
   not). The text after the label on the same line counts.
2. The first prose line under a heading named Executive Summary, Summary,
   Bottom line, TL;DR or Verdict.
3. The first prose line in the report.

A prose line is not a heading, table row, rule, code fence, quote or list
bullet, and has at least four words.

Usage: report_tldr.py <report.md> [max_chars]
"""
from __future__ import annotations

import re
import sys

LABELS = ("verdict", "bottom line", "tl;dr", "tldr", "summary", "executive summary")
LABEL_RE = re.compile(
    r"^\s*(?:[-*]\s+)?\**\s*(" + "|".join(re.escape(l) for l in LABELS) + r")\s*(?::\s*\**|\**\s*:)\s*(.*)$",
    re.IGNORECASE,
)
HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.*)$")
SUMMARY_HEADING_RE = re.compile(
    r"^(executive summary|summary|bottom line|tl;?dr|verdict)\b", re.IGNORECASE
)


def clean(text: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links and images
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"\s+", " ", text)
    return text.strip(" :-")


def is_prose(line: str) -> bool:
    s = line.strip()
    if not s or HEADING_RE.match(s):
        return False
    if s.startswith(("|", "```", "~~~", ">", "<!--", "---", "***", "===")):
        return False
    if re.match(r"^([-*+]|\d+[.)])\s", s):
        return False
    return len(clean(s).split()) >= 4


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[: max_chars - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def extract(md: str) -> str:
    lines = md.splitlines()
    # Skip YAML front matter.
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                lines = lines[i + 1 :]
                break
    body = []
    in_fence = False
    for line in lines:
        if line.strip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if not in_fence:
            body.append(line)

    # 1. A labelled line with its text on the same line.
    for line in body:
        if HEADING_RE.match(line):
            continue
        m = LABEL_RE.match(line)
        if m and len(m.group(2).split()) >= 2:
            text = clean(m.group(2))
            return "Verdict: " + text if m.group(1).lower() == "verdict" else text

    # 2. First prose line under a summary heading.
    under = False
    for line in body:
        h = HEADING_RE.match(line)
        if h:
            under = bool(SUMMARY_HEADING_RE.match(clean(h.group(1))))
            continue
        if under and is_prose(line):
            return clean(line)

    # 3. First prose line anywhere.
    for line in body:
        if is_prose(line):
            return clean(line)
    return ""


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    max_chars = int(argv[2]) if len(argv) > 2 else 200
    try:
        with open(argv[1], encoding="utf-8", errors="replace") as fh:
            md = fh.read()
    except OSError:
        return 0
    tldr = extract(md)
    if tldr:
        print(truncate(tldr, max_chars))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
