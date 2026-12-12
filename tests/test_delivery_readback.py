"""Delivery readback: present, missing, deleted, unreadable, capped, stuck/dead untouched."""
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import delivery_readback as dr  # noqa: E402

NOW = time.time()


def mkdb(tmp_path, rows):
    p = tmp_path / "data" / "outbox" / "outbox.db"
    p.parent.mkdir(parents=True)
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE outbox(id, agent, channel_id, message_ids, created_at, status)")
    c.executemany("INSERT INTO outbox VALUES(?,?,?,?,?,?)", rows)
    c.commit()
    c.close()
    return p


def fake(history, calls=None):
    """history: {channel: [ids]} -> fetch honouring `after` and the page size."""
    def f(ch, after, token):
        if calls is not None:
            calls.append((ch, after))
        if ch not in history:
            raise OSError("HTTPError")
        return [str(i) for i in sorted(history[ch]) if i > after][:dr.PAGE]
    return f


TOK = lambda agent: "t"  # noqa: E731


def test_present_missing_and_window(tmp_path):
    db = mkdb(tmp_path, [("a", "m", "C1", '["10","11"]', NOW - 60, "delivered"),
                         ("b", "m", "C1", '["12"]', NOW - 60, "delivered"),
                         ("old", "m", "C1", '["1"]', NOW - 99 * 3600, "delivered"),
                         ("d", "m", "C1", '[]', NOW - 60, "dead")])
    claims = dr.read_claims(db, NOW)
    assert sorted(m for _, m in claims[("m", "C1")]) == ["10", "11", "12"]
    res = dr.check(claims, fake({"C1": [10, 12, 13]}), TOK)
    assert res["missing"] == [("C1", "a", "11")] and res["unverified"] == []


def test_unreadable_channel_is_unverified_not_missing(tmp_path):
    db = mkdb(tmp_path, [("a", "m", "C9", '["5"]', NOW - 60, "delivered")])
    res = dr.check(dr.read_claims(db, NOW), fake({}), TOK)
    assert res == {"missing": [], "unverified": ["C9"]}


def test_no_token_is_unverified(tmp_path):
    db = mkdb(tmp_path, [("a", "m", "C1", '["5"]', NOW - 60, "delivered")])
    res = dr.check(dr.read_claims(db, NOW), fake({"C1": []}), lambda a: None)
    assert res["unverified"] == ["C1"] and res["missing"] == []


def test_page_cap_bounds_requests_and_skips_unreached_ids(tmp_path):
    ids = list(range(1000, 1000 + 450))
    db = mkdb(tmp_path, [("a", "m", "C1", '["1000"]', NOW - 60, "delivered"),
                         ("z", "m", "C1", '["1449"]', NOW - 60, "delivered")])
    calls = []
    res = dr.check(dr.read_claims(db, NOW), fake({"C1": ids}, calls), TOK, max_pages=2)
    assert len(calls) == 2
    assert res["missing"] == []          # 1449 is past the cap: unverified, not missing


def test_audit_once_per_change(tmp_path):
    res = {"missing": [("C1", "a", "11")], "unverified": []}
    fs = dr.audit(res, {})
    assert [f.kind for f in fs] == ["outbox-unlanded"]
    assert dr.audit(res, {"missing": ["C1:11"]}) == []
    assert dr.audit({"missing": [], "unverified": []}, {}) == []


def test_stage_off_by_default_and_token_not_in_findings(tmp_path):
    mkdb(tmp_path, [("a", "m", "C1", '["11"]', NOW - 60, "delivered")])
    assert dr.readback_stage(tmp_path, None, {}) == []
    fs = dr.readback_stage(tmp_path, None, {"delivery_readback": True},
                           fetch=fake({"C1": [12]}), token_for=lambda a: "SECRET", clock=NOW)
    assert len(fs) == 1 and "SECRET" not in json.dumps(fs[0].__dict__)
    assert dr.readback_stage(tmp_path, None, {"delivery_readback": True},
                             fetch=fake({"C1": [12]}), token_for=lambda a: "SECRET", clock=NOW) == []
