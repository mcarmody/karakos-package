"""Tests for core/bin/agy-ledger-turns.py: running totals become per-turn rows, once, on a temp ledger."""
from __future__ import annotations

import importlib.util
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import cost_ledger  # noqa: E402

spec = importlib.util.spec_from_file_location("agy_ledger_turns", ROOT / "bin" / "agy-ledger-turns.py")
turns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(turns)

NEON = "gemini-4-neon-medium"


def _add(db, rid, ts, sid, model, tin, cr, out, cost):
    con = cost_ledger.connect(db)
    con.execute("INSERT INTO cost_ledger (request_id, ts, host, agent, session_id, model, input_tokens,"
                " cache_read_tokens, output_tokens, cost_usd) VALUES (?,?,'pi','herald',?,?,?,?,?,?)",
                (rid, ts, sid, model, tin, cr, out, cost))
    con.commit()
    con.close()


@pytest.fixture
def ledger(tmp_path):
    db = tmp_path / "cost-ledger.db"
    _add(db, "agy_c1_1_11", "2026-12-20 10:00:00", "c1", NEON, 1000, 0, 100, 9.0)
    _add(db, "agy_c1_2_12", "2026-12-20 10:05:00", "c1", NEON, 1500, 4000, 150, 9.0)
    _add(db, "agy_c1_3_13", "2026-12-20 10:06:00", "c1", NEON, 200, 0, 20, 9.0)       # the total restarted
    _add(db, "agy_c2_1", "2026-12-22 08:00:00", "c2", "gemini-helium-medium", 1_000_000, 0, 0, 0.75)
    _add(db, "req_claude", "2026-12-20 10:00:00", "c1", "claude-opus-5-6", 5000, 0, 500, 1.0)
    return db


def _rows(db):
    con = sqlite3.connect(str(db))
    try:
        return {r[0]: r[1:] for r in con.execute(
            "SELECT request_id, input_tokens, cache_read_tokens, output_tokens, cost_usd FROM cost_ledger")}
    finally:
        con.close()


def test_dry_run_changes_nothing(ledger, capsys):
    before = _rows(ledger)
    assert turns.main(["--db", str(ledger), "--dry-run"]) == 0
    assert _rows(ledger) == before
    assert "would convert 4 row(s)" in capsys.readouterr().out
    assert list(ledger.parent.glob("*.before-agy-turns-*")) == []


def test_running_totals_become_turns_and_are_repriced(ledger):
    before = _rows(ledger)
    assert turns.main(["--db", str(ledger)]) == 0
    got = _rows(ledger)
    assert got["agy_c1_1_11"][:3] == (1000, 0, 100)
    assert got["agy_c1_2_12"][:3] == (500, 4000, 50)
    assert got["agy_c1_2_12"][3] == pytest.approx((500 * 3 + 4000 * 0.15 + 50 * 15) / 1e6, abs=1e-6)
    assert got["agy_c1_3_13"][:3] == (200, 0, 20)
    assert got["agy_c2_1"][3] == pytest.approx(1.50)  # Helium's rate, not Flash's 0.75
    assert got["req_claude"] == before["req_claude"]
    backup, = ledger.parent.glob("*.before-agy-turns-*")
    assert _rows(backup) == before


def test_second_run_is_a_no_op_and_a_late_row_is_converted(ledger):
    turns.main(["--db", str(ledger)])
    once = _rows(ledger)
    turns.main(["--db", str(ledger)])
    assert _rows(ledger) == once
    _add(ledger, "agy_c1_4_14", "2026-12-20 10:07:00", "c1", NEON, 260, 0, 25, 9.0)
    _add(ledger, "agy_c1_5_15_d", "2026-12-20 10:08:00", "c1", NEON, 7, 0, 3, 0.1)
    turns.main(["--db", str(ledger)])
    got = _rows(ledger)
    assert got["agy_c1_4_14"][:3] == (60, 0, 5)
    assert got["agy_c1_5_15_d"] == (7, 0, 3, 0.1)
    assert {k: got[k] for k in once} == once
