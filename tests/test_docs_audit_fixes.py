"""Regression checks for changelog and doc wording that drifted from the code."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _unreleased_section() -> str:
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("\n")
    start = lines.index("## [Unreleased]")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("## ["))
    return "\n".join(lines[start + 1:end])


def test_unreleased_has_one_heading_per_type():
    section = _unreleased_section()
    assert section.count("### Added") <= 1
    assert section.count("### Fixed") <= 1


def test_upgrading_does_not_claim_releases_page_is_complete():
    text = (ROOT / "docs" / "UPGRADING.md").read_text(encoding="utf-8")
    assert "full changelog is on the GitHub releases page" not in text


def test_dashboard_readme_matches_the_login_code():
    text = (ROOT / "dashboard" / "README.md").read_text(encoding="utf-8")
    assert "Empty disables login" not in text
    assert "fails closed" in text
