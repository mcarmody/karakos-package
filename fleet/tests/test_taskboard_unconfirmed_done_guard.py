"""tool_taskboard refuses status=done when the note says the fix is unconfirmed or open.

NIENNA habit `claimed-done-without-live-check`: an agent sets a row done while
its own note says "not confirmed", "unmerged PR", "still deferred". The guard
is mechanical so it does not depend on each agent reading the prose rules.
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(os.path.abspath(__file__)).parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import taskboard  # noqa: E402
import taskboard_mcp  # noqa: E402


def _patch(monkeypatch):
    seen = {"called": False}
    monkeypatch.setattr(taskboard_mcp, "_resolve_ref", lambda ref: ({"id": "abc12345", "title": "T"}, ""))

    def fake_update(**kw):
        seen["called"] = True
        seen.update(kw)
        return {"id": "abc12345", "title": "T"}

    monkeypatch.setattr(taskboard, "update_task", fake_update)
    return seen


@pytest.mark.parametrize("note", [
    "could not confirm the Vercel build finished",
    "fixed-in-code, PR unmerged",
    "reset still deferred",
])
def test_done_with_unconfirmed_note_is_refused(monkeypatch, note):
    seen = _patch(monkeypatch)
    out = taskboard_mcp.tool_taskboard("update", title="T", status="done", note=note)
    assert seen["called"] is False
    assert out.startswith("Refused:")


def test_refusal_names_the_matched_text(monkeypatch):
    _patch(monkeypatch)
    out = taskboard_mcp.tool_taskboard("update", title="T", status="done", summary="fixed-in-code, PR unmerged")
    assert "'unmerged'" in out or "'fixed-in-code'" in out


def test_done_with_verified_note_is_allowed(monkeypatch):
    seen = _patch(monkeypatch)
    out = taskboard_mcp.tool_taskboard(
        "update", title="T", status="done",
        note="merged PR 12, verified live on desktop via git log abc123",
    )
    assert seen["called"] is True and seen["status"] == "done"
    assert out.startswith("Updated task")


def test_in_review_with_unconfirmed_note_is_allowed(monkeypatch):
    seen = _patch(monkeypatch)
    taskboard_mcp.tool_taskboard("update", title="T", status="in-review", note="could not confirm the Vercel build finished")
    assert seen["called"] is True and seen["status"] == "in-review"


def test_done_with_no_note_is_allowed(monkeypatch):
    seen = _patch(monkeypatch)
    taskboard_mcp.tool_taskboard("update", title="T", status="done")
    assert seen["called"] is True and seen["status"] == "done"


@pytest.mark.parametrize("note", [
    "verified live; did not need a restart, it picks up on next run",
    "Nothing was not working; confirmed live via curl",
])
def test_negation_across_a_clause_break_is_allowed(monkeypatch, note):
    seen = _patch(monkeypatch)
    out = taskboard_mcp.tool_taskboard("update", title="T", status="done", note=note)
    assert seen["called"] is True and seen["status"] == "done"
    assert out.startswith("Updated task")
