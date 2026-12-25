"""cost-ledger-sync: the desktop/Pi merge of cost_ledger rows (CRICKHOLLOW P4 wave 2)."""
import importlib.util
import os
import pathlib
import shlex
import subprocess
import sys
from datetime import datetime, timezone

import pytest

ROOT = pathlib.Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import cost_ledger  # noqa: E402


def _load():
    spec = importlib.util.spec_from_file_location("cost_ledger_sync", ROOT / "bin" / "cost-ledger-sync.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(rid, host="desktop-wsl", cost=0.5):
    return {
        "request_id": rid,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "host": host,
        "agent": "amos",
        "session_id": "s-" + rid,
        "model": "claude-sonnet-5",
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": cost,
    }


@pytest.fixture
def mod(tmp_path, monkeypatch):
    monkeypatch.setenv("COST_LEDGER_DB", str(tmp_path / "ledger.db"))
    return _load()


def _local_ids():
    conn = cost_ledger.connect_ro()
    if conn is None:
        return set()
    try:
        return {r["request_id"] for r in conn.execute("SELECT request_id FROM cost_ledger")}
    finally:
        conn.close()


def test_remote_only_row_is_inserted_locally(mod, monkeypatch):
    monkeypatch.setattr(mod, "remote_rows", lambda remote, since: [_row("req_remote", host="pi")])
    pushed = []
    monkeypatch.setattr(mod, "push_remote", lambda remote, rows: pushed.append(rows) or 0)

    assert mod.main([]) == 0
    assert _local_ids() == {"req_remote"}
    assert pushed == []


def test_local_only_row_is_pushed_to_remote(mod, monkeypatch):
    cost_ledger.insert_rows(cost_ledger.connect(), [_row("req_local")])
    monkeypatch.setattr(mod, "remote_rows", lambda remote, since: [])
    pushed = []

    def fake_push(remote, rows):
        pushed.append((remote, [r["request_id"] for r in rows]))
        return len(rows)

    monkeypatch.setattr(mod, "push_remote", fake_push)

    assert mod.main(["--remote", "pi"]) == 0
    assert pushed == [("pi", ["req_local"])]
    assert _local_ids() == {"req_local"}


def test_row_on_both_sides_moves_nowhere(mod, monkeypatch):
    cost_ledger.insert_rows(cost_ledger.connect(), [_row("req_both")])
    monkeypatch.setattr(mod, "remote_rows", lambda remote, since: [_row("req_both", host="pi")])

    def boom(remote, rows):
        raise AssertionError("push_remote must not be called")

    monkeypatch.setattr(mod, "push_remote", boom)

    assert mod.main([]) == 0
    assert _local_ids() == {"req_both"}


def test_dry_run_inserts_and_pushes_nothing(mod, monkeypatch, capsys):
    cost_ledger.insert_rows(cost_ledger.connect(), [_row("req_local")])
    monkeypatch.setattr(mod, "remote_rows", lambda remote, since: [_row("req_remote", host="pi")])

    def boom(remote, rows):
        raise AssertionError("push_remote must not be called in dry-run")

    monkeypatch.setattr(mod, "push_remote", boom)

    assert mod.main(["--dry-run"]) == 0
    assert _local_ids() == {"req_local"}
    assert "pulled 1 pushed 1" in capsys.readouterr().out


def test_remote_failure_returns_1(mod, monkeypatch, capsys):
    def raises(remote, since):
        raise RuntimeError("ssh exit 255: no route to host")

    monkeypatch.setattr(mod, "remote_rows", raises)

    assert mod.main([]) == 1
    assert "remote failed" in capsys.readouterr().err


def test_remote_dump_compiles(mod):
    compile(mod.REMOTE_DUMP, "x", "exec")


def test_remote_insert_program_compiles_and_carries_rows(mod):
    src = mod.remote_insert_program([_row("req_x")])
    compile(src, "x", "exec")
    assert "req_x" in src


def test_remote_rows_quotes_since_for_ssh(mod, monkeypatch):
    captured = {}

    def fake_run(cmd, **kw):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod.remote_rows("pi", "2026-10-28 16:00:00") == []
    # ssh joins argv with spaces and the remote shell re-splits it: the timestamp must arrive as one argument.
    remote_words = shlex.split(" ".join(captured["cmd"][captured["cmd"].index("pi") + 1:]))
    assert remote_words == ["python3", "-", "2026-10-28 16:00:00"]


def test_effort_travels_both_ways(mod, monkeypatch):
    cost_ledger.insert_rows(cost_ledger.connect(), [dict(_row("req_local"), effort="high")])
    monkeypatch.setattr(mod, "remote_rows",
                        lambda remote, since: [dict(_row("req_remote", host="pi"), effort="medium")])
    pushed = []
    monkeypatch.setattr(mod, "push_remote", lambda remote, rows: pushed.extend(rows) or len(rows))

    assert mod.main([]) == 0
    assert [r["effort"] for r in pushed] == ["high"]
    conn = cost_ledger.connect_ro()
    try:
        got = {r["request_id"]: r["effort"] for r in conn.execute("SELECT request_id, effort FROM cost_ledger")}
    finally:
        conn.close()
    assert got == {"req_local": "high", "req_remote": "medium"}


def _run_dump(mod, home, since="2000-01-01 00:00:00"):
    p = subprocess.run([sys.executable, "-", since], input=mod.REMOTE_DUMP, capture_output=True,
                       text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, check=True)
    import json
    return json.loads(p.stdout)


def test_remote_dump_carries_effort(mod, tmp_path):
    home = tmp_path / "remote"
    db = home / ".karakos" / "data" / "cost-ledger.db"
    cost_ledger.insert_rows(cost_ledger.connect(db), [dict(_row("req_e"), effort="low")])
    rows = _run_dump(mod, home)
    assert [(r["request_id"], r["effort"]) for r in rows] == [("req_e", "low")]
    assert set(rows[0]) == set(mod.COLS)


def test_remote_dump_reads_a_ledger_without_effort(mod, tmp_path):
    import sqlite3
    home = tmp_path / "old"
    db = home / ".karakos" / "data" / "cost-ledger.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE cost_ledger (id INTEGER PRIMARY KEY, request_id TEXT UNIQUE, ts TEXT,"
                 " host TEXT, agent TEXT, session_id TEXT, model TEXT, input_tokens INTEGER,"
                 " output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER,"
                 " cost_usd REAL)")
    r = _row("req_old")
    conn.execute("INSERT INTO cost_ledger (request_id, ts, host, agent, session_id, model, input_tokens,"
                 " output_tokens, cache_read_tokens, cache_write_tokens, cost_usd) VALUES"
                 " (:request_id, :ts, :host, :agent, :session_id, :model, :input_tokens, :output_tokens,"
                 " :cache_read_tokens, :cache_write_tokens, :cost_usd)", r)
    conn.commit()
    conn.close()
    rows = _run_dump(mod, home)
    assert [x["request_id"] for x in rows] == ["req_old"]
    assert "effort" not in rows[0]
