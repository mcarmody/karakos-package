"""A taskboard note may not open with a check time later than the clock.

NIENNA N-2026-12-23-005, N-2026-12-23-080, N-2026-12-26-043: rows were stamped
5 to 14 minutes ahead of the moment they were written.
"""
import datetime
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import taskboard  # noqa: E402
import taskboard_mcp  # noqa: E402

NOW = datetime.datetime(2026, 12, 26, 8, 40, tzinfo=ZoneInfo("America/Los_Angeles"))


@pytest.mark.parametrize("note", [
    "Closed 2026-12-26 08:45 PT. Space was asked for.",
    "Still blocked. Checked 12-26 about 08:55 PT on the Pi: no change.",
    "2026-12-26 08:52 PT overnight board: running in the preview.",
    "Heartbeat 12-26 ~08:50 PT: both fixes merged.",
    "Checked 08:45 PT: no reply.",
])
def test_stamp_ahead_of_the_clock_refused(note):
    out = taskboard_mcp.future_time_refusal(note, now=NOW)
    assert out and "08:40 PT now" in out
    assert taskboard_mcp.future_time_refusal(None, note, now=NOW)


@pytest.mark.parametrize("note", [
    "Checked 2026-12-26 08:40 PT: no reply.",
    "Checked 2026-12-26 08:41 PT: no reply.",               # the call itself takes time
    "Checked 2026-12-25 21:10 PT: no reply.",                # another day
    "Checked 23:50 PT: no reply.",                           # undated, last night
    "Still open. Next check after about 12:30 PT, same commands.",
    "oneshot-c-drive-low fires at 10:00 PT to find the writer.",
    "PR 3149 merged 2026-12-26 09:02Z.",
    "Backstop timer: 20:00 PT.",
    "",
])
def test_true_stamps_and_plans_pass(note):
    assert taskboard_mcp.future_time_refusal(note, now=NOW) is None


def test_both_write_paths_refuse(monkeypatch):
    late = datetime.datetime.now(ZoneInfo("America/Los_Angeles")) + datetime.timedelta(minutes=10)
    if late.hour == 0 and late.minute < 12:
        pytest.skip("ten minutes from now is tomorrow")
    note = f"Checked {late:%Y-%m-%d %H:%M} PT: no change."
    assert taskboard_mcp.update_text_refusal("blocked", note)
    monkeypatch.setattr(taskboard_mcp, "_resolve_ref", lambda ref: ({"id": "abc12345", "title": "T"}, ""))
    monkeypatch.setattr(taskboard, "update_task", lambda **kw: pytest.fail("write reached update_task"))
    assert taskboard_mcp.tool_taskboard("update", title="T", status="blocked", summary=note).startswith("Refused:")
