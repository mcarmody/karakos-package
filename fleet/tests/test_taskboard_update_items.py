#!/usr/bin/env python3
"""taskboard update — the `items` field must actually persist.

The bug this pins (found 2026-07-24): `tool_taskboard(action="update", ...)`
accepted `items`, advertised it in the MCP input schema, passed it to nothing,
and returned "Updated task [id]: title" anyway. `update_task` had no `items`
parameter at all, so a scope rewrite was silently dropped while reporting
success.

That is the expensive shape of bug: a rewritten item saying not to do something
evaporates, and the old instruction stays on the board looking freshly reviewed.

Run: .venv/bin/python tests/test_taskboard_update_items.py
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))

import taskboard
import taskboard_mcp


def _isolate(tmpdir):
    """Point the module at a throwaway vault so tests never touch the real board."""
    taskboard.VAULT_TASKS = Path(tmpdir)
    (Path(tmpdir) / taskboard.DEFAULT_FILE).write_text("# Test Board\n\n")


def test_update_replaces_items():
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard.create_task(title="Scope test", assigned="amos",
                              items=["original one", "original two"])

        taskboard.update_task(title="Scope test", items=["rewritten"])
        task = taskboard.get_task(title="Scope test")

        texts = [i["text"] for i in task["items"]]
        assert texts == ["rewritten"], f"items not replaced: {texts}"
    print("  ok  update_task(items=...) replaces the checklist")


def test_update_persists_to_disk():
    """In-memory dict updates are worthless if the render/rewrite drops them."""
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard.create_task(title="Disk test", assigned="amos", items=["stale"])
        taskboard.update_task(title="Disk test", items=["fresh scope"])

        raw = (Path(td) / taskboard.DEFAULT_FILE).read_text()
        assert "fresh scope" in raw, "new item never reached the file"
        assert "stale" not in raw, "old item survived on disk"
    print("  ok  replaced items are written to the board file")


def test_omitting_items_preserves_them():
    """A status-only update must not blank the checklist."""
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard.create_task(title="Preserve test", assigned="amos",
                              items=["keep me", "and me"])

        taskboard.update_task(title="Preserve test", status="in-progress")
        task = taskboard.get_task(title="Preserve test")

        assert [i["text"] for i in task["items"]] == ["keep me", "and me"], \
            "status-only update clobbered the checklist"
        assert task["status"] == "In-progress"
    print("  ok  omitting items leaves the existing checklist intact")


def test_mcp_wrapper_threads_items_through():
    """The regression proper — the MCP layer is where it was dropped."""
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard_mcp.tool_taskboard("create", title="MCP test", assigned="amos",
                                     items="old a\nold b\n**Estimate:** ~5 min agent time · ~0.05% of the weekly limit")

        # Deliberate full replace: the guard refuses drops unless the marker is present.
        result = taskboard_mcp.tool_taskboard("update", title="MCP test",
                                              items="new a\nnew b\nnew c\nREPLACE-CHECKLIST")
        task = taskboard.get_task(title="MCP test")

        texts = [i["text"] for i in task["items"]]
        assert texts == ["new a", "new b", "new c"], \
            f"MCP update dropped items (the original bug): {texts}"
        assert "items" in result, \
            f"return value must name what it set, not just claim success: {result!r}"
    print("  ok  MCP update threads items through and reports what it set")


def test_update_reports_nothing_when_nothing_set():
    """A no-op update must not read as a successful edit."""
    with tempfile.TemporaryDirectory() as td:
        _isolate(td)
        taskboard_mcp.tool_taskboard("create", title="Noop test", assigned="amos",
                                     items="untouched\n**Estimate:** ~5 min agent time · ~0.05% of the weekly limit")

        result = taskboard_mcp.tool_taskboard("update", title="Noop test")
        assert "nothing" in result, \
            f"no-op update should say so, not imply an edit landed: {result!r}"
    print("  ok  a no-op update says 'nothing' instead of implying an edit")


def main():
    print("taskboard update — items persistence")
    print("-" * 55)
    failures = 0
    for test in (
        test_update_replaces_items,
        test_update_persists_to_disk,
        test_omitting_items_preserves_them,
        test_mcp_wrapper_threads_items_through,
        test_update_reports_nothing_when_nothing_set,
    ):
        try:
            test()
        except Exception as e:
            # Not just AssertionError: the pre-fix failure mode is a TypeError
            # from update_task() having no `items` parameter, and that must be
            # reported as a failure rather than aborting the remaining tests.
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
