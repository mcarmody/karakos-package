#!/usr/bin/env python3
"""taskboard — the `in-review` status round-trips correctly.

Added alongside the task-board dispatch feature: a dispatched
build now walks the ticket through in-progress -> in-review -> done/ready as
it moves through build_queue's own lifecycle (invoke-build.sh calls
`taskboard-update.sh <task_id> in-review` once a PR is open; the dashboard's
approve/reject buttons and build-queue-reconcile.py's review-drift pass both
write back through taskboard.update_task()). None of that means anything if
"in-review" isn't a value the board actually accepts, renders, and re-parses
byte-for-byte — this pins that.

Run: python3 tests/test_taskboard_in_review_status.py
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))

import taskboard
import taskboard_mcp


def _isolate(tmpdir):
    taskboard.VAULT_TASKS = Path(tmpdir)
    (Path(tmpdir) / taskboard.DEFAULT_FILE).write_text("# Test Board\n\n")


def test_in_review_is_a_valid_status():
    assert "in-review" in taskboard.VALID_STATUSES
    print("  ok  'in-review' is in taskboard.VALID_STATUSES")


def test_in_review_is_a_valid_mcp_status_enum():
    assert "in-review" in taskboard_mcp.TASKBOARD_TOOL_DEF["inputSchema"]["properties"]["status"]["enum"]
    print("  ok  'in-review' is in the MCP tool's status enum")


def test_update_to_in_review_round_trips():
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard.create_task(title="Dispatch round-trip", assigned="amos", status="in-progress")

        taskboard.update_task(title="Dispatch round-trip", status="in-review")
        task = taskboard.get_task(title="Dispatch round-trip")

        assert task["status"] == "In-review", f"unexpected stored status: {task['status']!r}"
    print("  ok  update_task(status='in-review') persists and re-parses")


def test_in_review_survives_a_full_reload_from_disk():
    """Not just the in-memory dict — the rendered file must parse back the same."""
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard.create_task(title="Reload check", assigned="amos", status="pending")
        taskboard.update_task(title="Reload check", status="in-review")

        raw = (Path(td) / taskboard.DEFAULT_FILE).read_text()
        assert "- **Status:** In-review" in raw, f"in-review status not written to disk:\n{raw}"

        tasks = taskboard.list_tasks()
        reloaded = next(t for t in tasks if t["title"] == "Reload check")
        assert reloaded["status"] == "In-review"
    print("  ok  in-review round-trips through a fresh list_tasks() disk read")


def test_mcp_wrapper_accepts_in_review():
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard_mcp.tool_taskboard("create", title="MCP in-review test", assigned="amos",
                                     items="**Estimate:** ~5 min agent time · ~0.05% of the weekly limit")
        result = taskboard_mcp.tool_taskboard("update", title="MCP in-review test", status="in-review")
        assert "status" in result

        task = taskboard.get_task(title="MCP in-review test")
        assert task["status"] == "In-review"
    print("  ok  MCP taskboard tool sets in-review through the same path invoke-build.sh uses")


def main():
    print("taskboard — in-review status")
    print("-" * 55)
    failures = 0
    for test in (
        test_in_review_is_a_valid_status,
        test_in_review_is_a_valid_mcp_status_enum,
        test_update_to_in_review_round_trips,
        test_in_review_survives_a_full_reload_from_disk,
        test_mcp_wrapper_accepts_in_review,
    ):
        try:
            test()
        except Exception as e:
            failures += 1
            print(f"  FAIL  {test.__name__}: {type(e).__name__}: {e}")
    print("-" * 55)
    if failures:
        print(f"{failures} failed")
        return 1
    print("all green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
