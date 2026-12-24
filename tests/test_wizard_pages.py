"""The setup pages must load from their own origin alone, under a strict CSP."""
import re
from pathlib import Path

import pytest

WIZARD = Path(__file__).resolve().parent.parent / "wizard"
PAGES = sorted(WIZARD.glob("*.html"))
SCRIPTS = sorted((WIZARD / "js").glob("*.js"))


def test_there_are_pages():
    assert {p.name for p in PAGES} >= {"index.html", "google.html"} and SCRIPTS


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_page_has_nothing_inline_or_foreign(page):
    html = page.read_text()
    assert not re.search(r"<style|\sstyle=|\son\w+=", html)
    assert all(re.search(r'\ssrc="', tag) for tag in re.findall(r"<script[^>]*>", html))
    for ref in re.findall(r'(?:src|href)="([^"#]+)"', html):
        assert (WIZARD / ref).is_file(), f"{ref} is not in wizard/"


def test_styles_load_only_local_files():
    for ref in re.findall(r'url\("?([^")]+)"?\)', (WIZARD / "style.css").read_text()):
        assert (WIZARD / ref).is_file(), ref


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_writes_no_markup(script):
    js = script.read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", js)
    assert "localStorage" not in js
    for ref in re.findall(r'from "([^"]+)"', js):
        assert (script.parent / ref).is_file(), ref
