"""Consistency lint for a code review's Scorecard against its Issues section.

A review's `## Scorecard` table gives each category a Notes cell. Notes that
state an absolute ("a single failed push disables alerts", "always", "never")
can overstate what the `## Issues` section actually says ("two consecutive
failures or slow runs"). This module flags those clauses so the review text
can carry a warning. It is advisory only: review.sh appends the warnings and
never fails on lint errors.

Usage as a filter:
    printf '%s' "$REVIEW" | python3 -I core/lib/scorecard_lint.py
"""
import re
import sys

ABSOLUTE_RES = [
    re.compile(r"\b(a|one|any)\s+single\b", re.IGNORECASE),
    re.compile(r"\bsingle\s+\w+", re.IGNORECASE),
    re.compile(r"\b(a|one|any)\s+(failed|failure|error|miss|timeout|retry)\b", re.IGNORECASE),
    re.compile(r"\balways\b|\bnever\b|\bevery\b", re.IGNORECASE),
]

QUALIFIER_RE = re.compile(
    r"\b(two|three|consecutive|repeated|both)\b|\bonly when\b|\bonly if\b"
    r"|\bafter \d+|\bpast \d+",
    re.IGNORECASE,
)

STOPWORDS = {
    "that", "this", "with", "from", "into", "then", "than", "when", "were",
    "have", "has", "been", "are", "is", "its", "for", "not", "but", "also",
    "over", "only", "each", "they", "them", "their", "there", "here", "what",
    "which", "while", "will", "would", "could", "should", "about", "after",
    "before", "some", "such", "more", "most", "very", "just", "like", "stay",
    "make", "makes", "made", "does", "done", "being", "under", "onto", "upon",
}

SCORECARD_HEADING_RE = re.compile(r"^##[ \t]*Scorecard\b", re.IGNORECASE | re.MULTILINE)
ISSUES_HEADING_RE = re.compile(r"^##[ \t]*Issues\b", re.IGNORECASE | re.MULTILINE)
ANY_HEADING_RE = re.compile(r"^##[ \t]", re.MULTILINE)
SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
WORD_RE = re.compile(r"[a-z0-9]+")


def _scorecard_rows(review_text):
    """Yield (category, notes) for each data row of the Scorecard table."""
    m = SCORECARD_HEADING_RE.search(review_text)
    if not m:
        return
    body = review_text[m.end():]
    nxt = ANY_HEADING_RE.search(body)
    if nxt:
        body = body[:nxt.start()]
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if all(SEPARATOR_CELL_RE.match(c) for c in cells if c):
            continue
        if cells[0].lower() == "category":
            continue
        yield cells[0], cells[2]


def _issues_text(review_text):
    m = ISSUES_HEADING_RE.search(review_text)
    return review_text[m.end():] if m else ""


def _words(text):
    return {
        w for w in WORD_RE.findall(text.lower())
        if len(w) >= 4 and w not in STOPWORDS
    }


def _absolute(clause):
    return any(r.search(clause) for r in ABSOLUTE_RES)


def lint(review_text):
    """Return one warning string per Scorecard clause that overstates Issues."""
    warnings = []
    if not isinstance(review_text, str):
        return warnings
    rows = list(_scorecard_rows(review_text))
    if not rows:
        return warnings
    issues = _issues_text(review_text)
    if not issues.strip() or not QUALIFIER_RE.search(issues):
        return warnings
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(issues) if s.strip()]
    sentence_words = [(s, _words(s)) for s in sentences]

    for category, notes in rows:
        for raw in notes.split(";"):
            clause = raw.strip()
            if not clause or not _absolute(clause):
                continue
            clause_words = _words(clause)
            for sentence, words in sentence_words:
                if len(clause_words & words) >= 2:
                    warnings.append(
                        f'Scorecard ({category}): "{clause}" may overstate '
                        f'Issues: "{sentence}"'
                    )
                    break
    return warnings


if __name__ == "__main__":
    for line in lint(sys.stdin.read()):
        print(line)
