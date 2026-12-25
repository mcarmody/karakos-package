"""A finished row is not rewritten as cancelled (NIENNA N-2026-10-31-015).

Run: python3 -m pytest tests/test_taskboard_cancel_finished.py -q
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(os.path.abspath(__file__)).parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import taskboard  # noqa: E402


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(taskboard, "VAULT_TASKS", tmp_path)
    return taskboard


def _make(board, title, status):
    t = board.create_task(title=title, assigned="amos")
    board.update_task(task_id=t["id"], status=status)
    return t["id"]


@pytest.mark.parametrize("status", ["done", "completed"])
def test_finished_row_cannot_be_cancelled(board, status):
    tid = _make(board, "finished " + status, status)
    with pytest.raises(board.FinishedRowCancelError):
        board.update_task(task_id=tid, status="cancelled")
    assert board.get_task(task_id=tid)["status"].lower() == status


def test_open_row_can_be_cancelled(board):
    tid = _make(board, "open row", "in-progress")
    board.update_task(task_id=tid, status="cancelled")
    assert board.get_task(task_id=tid)["status"] == "Cancelled"
