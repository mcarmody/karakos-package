"""Effort on cost_ledger rows (effort-in-audit-logs, 2026-11-29)."""
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))
import cost_ledger  # noqa: E402
import cost_telemetry  # noqa: E402


def _kv(k, v):
    return {"key": k, "value": {"stringValue": str(v)}}


def _payload(res_attrs, rec_attrs):
    return {"resourceLogs": [{
        "resource": {"attributes": [_kv(k, v) for k, v in res_attrs.items()]},
        "scopeLogs": [{"logRecords": [{
            "body": {"stringValue": "claude_code.api_request"},
            "attributes": [_kv("request_id", "req-1"), _kv("model", "m"), _kv("cost_usd", "0.5")]
            + [_kv(k, v) for k, v in rec_attrs.items()],
        }]}],
    }]}


def test_record_effort_beats_resource_effort():
    rows = cost_ledger.parse_otlp_logs(_payload({"karakos.effort": "low"}, {"effort": "high"}))
    assert rows[0]["effort"] == "high"


def test_reasoning_effort_record_attribute_is_second_choice():
    rows = cost_ledger.parse_otlp_logs(_payload({"karakos.effort": "low"}, {"reasoning_effort": "medium"}))
    assert rows[0]["effort"] == "medium"


def test_falls_back_to_resource_attribute():
    rows = cost_ledger.parse_otlp_logs(_payload({"karakos.effort": "xhigh"}, {}))
    assert rows[0]["effort"] == "xhigh"


def test_none_when_neither_set():
    rows = cost_ledger.parse_otlp_logs(_payload({}, {}))
    assert rows[0]["effort"] is None


def test_insert_rows_stores_effort_and_connect_migrates_old_table(tmp_path):
    db = tmp_path / "ledger.db"
    old = sqlite3.connect(db)  # a ledger written before the effort column existed
    old.executescript(cost_ledger.SCHEMA)
    old.commit()
    old.close()
    conn = cost_ledger.connect(db)
    assert "effort" in {r[1] for r in conn.execute("PRAGMA table_info(cost_ledger)")}
    rows = cost_ledger.parse_otlp_logs(_payload({"karakos.agent": "a"}, {"effort": "high"}))
    assert cost_ledger.insert_rows(conn, rows) == 1
    assert conn.execute("SELECT effort FROM cost_ledger").fetchall() == [("high",)]
    # a row dict without an effort key still inserts (NULL)
    bare = {k: v for k, v in rows[0].items() if k != "effort"}
    bare["request_id"] = "req-2"
    assert cost_ledger.insert_rows(conn, [bare]) == 1
    assert conn.execute("SELECT effort FROM cost_ledger WHERE request_id='req-2'").fetchall() == [(None,)]


def test_cost_telemetry_env_adds_effort(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_ENABLE_TELEMETRY", raising=False)
    e = cost_telemetry.env("amos", host="h", effort="high")
    assert e["OTEL_RESOURCE_ATTRIBUTES"] == "karakos.agent=amos,karakos.host=h,karakos.effort=high"
    assert "karakos.effort" not in cost_telemetry.env("amos", host="h")["OTEL_RESOURCE_ATTRIBUTES"]
    assert cost_telemetry.child_env("amos", base={}, effort="low")["OTEL_RESOURCE_ATTRIBUTES"].endswith(",karakos.effort=low")


def test_model_effort_suffix():
    assert cost_telemetry.model_effort("gemini-4-hydrogen-high") == "high"
    assert cost_telemetry.model_effort("gemini-4-hydrogen-xhigh") == "xhigh"
    assert cost_telemetry.model_effort("agy-sonnet") is None
    assert cost_telemetry.model_effort(None) is None
