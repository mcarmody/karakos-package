"""`taskboard` list shows, on open rows, the newest past date and the next date their notes name.

2026-12-22 to 12-27: six HAMA review runs in a row reported that the list "prints no due or
touched dates", so the step that looks for stale rows could not be done.
"""
import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))
import taskboard  # noqa: E402
import taskboard_mcp as tm  # noqa: E402

TODAY = datetime.date(2026, 12, 28)


def task(status, *notes, title="Row"):
    return {"id": "abcd1234", "title": title, "assigned": "Amos", "status": status, "priority": "Low",
            "items": [{"status": "done", "text": n} for n in notes]}


def test_open_row_shows_newest_past_and_nearest_future_date():
    t = task("Pending", "2026-10-12 asked", "2026-12-01 10:00 PT: checked", "call 2027-02-01, then 2027-01-05")
    assert tm._date_tags(t, TODAY) == "  [last date in notes 2026-12-01] [next date in notes 2027-01-05]"


def test_today_counts_as_past_and_bad_or_embedded_dates_are_ignored():
    t = task("Blocked", "2026-12-28 now", "2027-13-45", "id 1-2027-01-05-9")
    assert tm._date_tags(t, TODAY) == "  [last date in notes 2026-12-28]"


def test_row_without_dates_says_so_and_closed_rows_stay_as_they_were():
    assert tm._date_tags(task("Pending", "nothing"), TODAY) == "  [no past date in notes]"
    assert tm._date_tags(task("Done", "2026-12-01"), TODAY) == ""
    assert tm._date_tags(task("Cancelled", "2026-12-01"), TODAY) == ""


def test_list_prints_the_tags(monkeypatch):
    monkeypatch.setattr(taskboard, "list_tasks", lambda **k: [
        task("Pending", "2026-10-12 asked"), task("Done", "2026-10-13", title="Old")])
    a, b = tm.tool_taskboard("list").splitlines()
    assert a.endswith("[last date in notes 2026-10-12]") and b.endswith("Done Low")
