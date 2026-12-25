"""The Scorecard lint flags a Notes clause whose absolute wording the Issues section contradicts.

A review's Scorecard can state in absolute terms what its Issues body says is
conditional. The lint is advisory; these tests pin what it flags and what it leaves alone.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))
import scorecard_lint as sl  # noqa: E402

ISSUES_BODY = (
    "Two consecutive failures or slow runs (WiFi, timeout 240) put the replica "
    "past 10 minutes. From then on every desktop agent is skipped; push failed "
    "alerts are off."
)


def _review(notes_robustness, issues=ISSUES_BODY):
    return (
        "# Review\n\n"
        "## Scorecard\n\n"
        "| Category | Rating | Notes |\n"
        "|---|---|---|\n"
        f"| Robustness | WARN | {notes_robustness} |\n"
        "| Correctness | OK | Parsing is straightforward |\n\n"
        "## Issues\n\n"
        f"{issues}\n\n"
        "## Verdict\n\nRequest changes.\n"
    )


def test_absolute_clause_contradicting_issues_is_flagged():
    notes = ('A single failed push disables Amos stuck-leg alerts; '
             'a missing replica prints "inf min"')
    warnings = sl.lint(_review(notes))
    assert len(warnings) == 1
    assert warnings[0].startswith('Scorecard (Robustness): "A single failed push disables Amos stuck-leg alerts" may overstate Issues: "')
    assert "push failed" in warnings[0]


def test_unrelated_note_with_unrelated_issues_is_not_flagged():
    review = _review(
        "Missing null check in parse",
        issues="The parser returns None on empty input and the caller does not guard it.",
    )
    assert sl.lint(review) == []


def test_absolute_clause_without_qualifier_in_issues_is_not_flagged():
    review = _review(
        "A single failed push disables Amos stuck-leg alerts",
        issues="A failed push disables the alert until the next successful push.",
    )
    assert sl.lint(review) == []


def test_review_without_scorecard_returns_empty_list():
    review = "## Issues\n\nTwo consecutive failures put the replica past 10 minutes.\n"
    assert sl.lint(review) == []
