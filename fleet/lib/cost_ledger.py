"""cost_ledger.py - the ONE ledger of Claude Code API spend for the household.

Every Claude Code process (interactive, headless, `claude -p`, build agents,
karakos-host sessions) exports an OpenTelemetry `claude_code.api_request`
log event per API call (CLAUDE_CODE_ENABLE_TELEMETRY=1, OTEL_LOGS_EXPORTER=otlp,
http/json). bin/cost-ledger-receiver.py, running on the Pi, turns each event
into one row here. Nothing else records cost: cost_events (agent-server.db) is
read-only history as of 2026-10-11.

Stdlib only. Both the receiver and every reader import this module so the
schema and the OTLP parsing live in exactly one place.

Dedupe key: the API `request_id` (req_...), falling back to `client_request_id`,
then to a hash of session/sequence/timestamp, so a retried export never doubles
a request.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

# About $28 of list-price spend is 1% of the weekly limit (measured 2026-09-29
# to 10-02; set by PR #430, estimate rule; the CLAUDE.md section went 2026-12-12).
USD_PER_PCT = 28.0

# Percent of the weekly limit per million price-weighted tokens, per model family.
# Source: bin/usage-token-fit.py cumulative per-family fit, 2026-10-20 (n=996, R2=0.999).
# Weights per token: input 1, cache write 2, cache read 0.1, output 5 (the fit's own W table).
# A family not listed here (haiku, hydrogen, helium, neon, carbon, other) falls back to cost_usd / USD_PER_PCT.
PCT_PER_M_WEIGHTED = {
    "opus": 0.1259,
    "sonnet": 0.0727,
    "flash": 0.6807,
    "argon": 9.4640,
}
TOKEN_WEIGHTS = {"input": 1.0, "cache_write": 2.0, "cache_read": 0.1, "output": 5.0}

GEMINI_RATE_TIERS = {
    "flash": [
        ("2026-12-31", {"input": 0.75, "cache_read": 0.075, "output": 3.75}),
        (None, {"input": 1.50, "cache_read": 0.15, "output": 7.50}),
    ],
    "argon": [
        ("2026-11-30", {"input": 2.00, "cache_read": 0.10, "output": 10.00}),
        (None, {"input": 4.00, "cache_read": 0.20, "output": 20.00}),
    ],
    "hydrogen": [
        (None, {"input": 1.50, "cache_read": 0.075, "output": 7.50}),
    ],
    "neon": [
        (None, {"input": 3.00, "cache_read": 0.15, "output": 15.00}),
    ],
    # Helium standard tier, Google's Gemini API pricing page read 2026-12-22: $1.50 in, $0.075 cache, $7.50 out.
    "helium": [
        (None, {"input": 1.50, "cache_read": 0.075, "output": 7.50}),
    ],
    # Carbon standard tier, Google's Gemini API pricing page read 2026-12-18: $4.00 in, $0.20 cache, $20.00 out.
    "carbon": [
        (None, {"input": 4.00, "cache_read": 0.20, "output": 20.00}),
    ],
}


def gemini_rates(fam: str, on: Optional[date | str] = None) -> Optional[dict[str, float]]:
    """Standard-tier per-1M-token rates for a Gemini family on a UTC date (inclusive last day)."""
    tiers = GEMINI_RATE_TIERS.get(fam)
    if not tiers:
        return None
    if on is None:
        day = datetime.now(timezone.utc).date().isoformat()
    elif isinstance(on, datetime):
        day = on.date().isoformat()
    elif isinstance(on, date):
        day = on.isoformat()
    else:
        day = str(on)[:10]
    for last_day, rates in tiers:
        if last_day is None or last_day >= day:
            return rates
    return None


def model_family(model):
    m = (model or "").lower()
    if "hydrogen" in m:
        return "hydrogen"
    if "helium" in m:
        return "helium"
    if "neon" in m:
        return "neon"
    if "carbon" in m:
        return "carbon"
    if "argon" in m:
        return "argon"
    if "flash" in m or m.startswith("gemini"):
        return "flash"
    for fam in ("opus", "sonnet", "haiku"):
        if fam in m:
            return fam
    return "other"


def gemini_cost_usd(
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    thinking_tokens: int = 0,
    on: Optional[date | str] = None,
) -> float:
    """USD for one agy usage block, priced on output_tokens only: agy's output_tokens already
    includes thinking, so thinking_tokens is accepted but not added (2026-11-29)."""
    fam = model_family(model)
    r = gemini_rates(fam, on)
    if not r:
        return 0.0
    return (
        (input_tokens or 0) * r["input"]
        + (cache_read_tokens or 0) * r["cache_read"]
        + (output_tokens or 0) * r["output"]
    ) / 1e6


def row_pct(model, input_tokens, output_tokens, cache_read, cache_write, cost_usd):
    """Percent of the weekly limit for one aggregate of requests of a single model."""
    fam = model_family(model)
    coef = PCT_PER_M_WEIGHTED.get(fam)
    if coef is None:
        return (cost_usd or 0.0) / USD_PER_PCT
    w = (input_tokens * TOKEN_WEIGHTS["input"] + cache_write * TOKEN_WEIGHTS["cache_write"]
         + cache_read * TOKEN_WEIGHTS["cache_read"] + output_tokens * TOKEN_WEIGHTS["output"])
    return w / 1e6 * coef

UNATTRIBUTED = "unattributed"
API_REQUEST_BODY = "claude_code.api_request"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cost_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL UNIQUE,
    ts TEXT NOT NULL,                 -- UTC 'YYYY-MM-DD HH:MM:SS'
    host TEXT NOT NULL,
    agent TEXT NOT NULL,
    session_id TEXT,
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cost_ledger_ts ON cost_ledger(ts);
CREATE INDEX IF NOT EXISTS idx_cost_ledger_agent_ts ON cost_ledger(agent, ts);
"""


def db_path() -> Path:
    env = os.environ.get("COST_LEDGER_DB")
    if env:
        return Path(env)
    return Path.home() / ".karakos" / "data" / "cost-ledger.db"


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    """Read-write connection; creates the file and schema, and adds columns newer than the table."""
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    # effort (2026-11-29): the effort level the request ran at, from karakos.effort / the record's effort.
    # NULL for every older row.
    if "effort" not in {r[1] for r in conn.execute("PRAGMA table_info(cost_ledger)")}:
        conn.execute("ALTER TABLE cost_ledger ADD COLUMN effort TEXT")
        conn.commit()
    return conn


def connect_ro(path: Optional[Path] = None) -> Optional[sqlite3.Connection]:
    """Read-only connection, or None when this host has no ledger file."""
    p = Path(path) if path else db_path()
    if not p.exists():
        return None
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


# -- OTLP/HTTP JSON parsing ----------------------------------------------------------------

def _anyvalue(v: dict):
    if not isinstance(v, dict):
        return None
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:                       # OTLP JSON encodes int64 as a string
        try:
            return int(v["intValue"])
        except (TypeError, ValueError):
            return None
    return None


def _attrs(lst) -> dict:
    out = {}
    for kv in lst or []:
        if isinstance(kv, dict) and "key" in kv:
            out[kv["key"]] = _anyvalue(kv.get("value"))
    return out


def _num(v, cast=float, default=0):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return default


def _ts(rec: dict, attrs: dict) -> str:
    nano = rec.get("timeUnixNano")
    dt = None
    try:
        if nano:
            dt = datetime.fromtimestamp(int(nano) / 1e9, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        dt = None
    if dt is None:
        et = attrs.get("event.timestamp")
        if isinstance(et, str):
            try:
                dt = datetime.fromisoformat(et.replace("Z", "+00:00"))
            except ValueError:
                dt = None
    if dt is None:
        dt = datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_otlp_logs(payload: dict, default_host: str = "unknown") -> list[dict]:
    """Rows (dicts matching cost_ledger columns) for every api_request event in
    an OTLP/HTTP JSON logs payload. Everything else (user_prompt, tool_result,
    ...) is ignored, and identity attributes (user.email, ids) are never read. `default_host`
    (the receiver's name for the sender's address) fills in karakos.host when an
    interactive session's settings.json could not set it."""
    rows: list[dict] = []
    for rl in (payload or {}).get("resourceLogs") or []:
        res = _attrs(((rl or {}).get("resource") or {}).get("attributes"))
        for sl in (rl or {}).get("scopeLogs") or []:
            for rec in (sl or {}).get("logRecords") or []:
                a = _attrs(rec.get("attributes"))
                body = _anyvalue(rec.get("body") or {})
                if not (body == API_REQUEST_BODY or a.get("event.name") == "api_request"):
                    continue
                get = lambda k: a.get(k) if a.get(k) not in (None, "") else res.get(k)  # noqa: E731
                ts = _ts(rec, a)
                sid = a.get("session.id")
                rid = a.get("request_id") or a.get("client_request_id")
                if not rid:
                    rid = "synth_" + hashlib.sha1(
                        f"{sid}|{a.get('event.sequence')}|{ts}|{a.get('model')}".encode()
                    ).hexdigest()[:24]
                cost = a.get("cost_usd")
                if cost is None and a.get("cost_usd_micros") is not None:
                    cost = _num(a.get("cost_usd_micros")) / 1e6
                effort = next((v for v in (a.get("effort"), a.get("reasoning_effort"), res.get("karakos.effort"))
                               if v not in (None, "")), None)
                rows.append({
                    "effort": str(effort) if effort is not None else None,
                    "request_id": str(rid),
                    "ts": ts,
                    "host": str(get("karakos.host") or default_host),
                    "agent": str(get("karakos.agent") or UNATTRIBUTED),
                    "session_id": sid,
                    "model": a.get("model"),
                    "input_tokens": _num(a.get("input_tokens"), int),
                    "output_tokens": _num(a.get("output_tokens"), int),
                    "cache_read_tokens": _num(a.get("cache_read_tokens"), int),
                    "cache_write_tokens": _num(a.get("cache_creation_tokens"), int),
                    "cost_usd": _num(cost, float),
                })
    return rows


def insert_rows(conn: sqlite3.Connection, rows: Iterable[dict]) -> int:
    """Insert rows, skipping request ids already present. Returns rows added."""
    n = 0
    for r in rows:
        cur = conn.execute(
            "INSERT OR IGNORE INTO cost_ledger (request_id, ts, host, agent, session_id, model,"
            " input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, effort)"
            " VALUES (:request_id, :ts, :host, :agent, :session_id, :model, :input_tokens,"
            " :output_tokens, :cache_read_tokens, :cache_write_tokens, :cost_usd, :effort)",
            {"effort": None, **r})
        n += cur.rowcount
    conn.commit()
    return n


# -- readers (the only place anyone sums cost) ---------------------------------------------

def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def tokens_in_window(agent: str, window_sec: float, path: Optional[Path] = None) -> int:
    """All tokens (input + output + cache read + cache write) this agent spent in
    the trailing window; the unit the token_budget_4h gates were always in.
    0 when this host has no ledger (fails open, like the gates always did)."""
    conn = connect_ro(path)
    if conn is None:
        return 0
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens), 0)"
            " FROM cost_ledger WHERE agent = ? AND ts >= ?",
            (agent, _utc(time.time() - float(window_sec)))).fetchone()
        return int(row[0] or 0)
    finally:
        conn.close()


SESSION_IDS_MAX = 200


def tokens_in_window_for_sessions(session_ids: list[str], window_sec: float, path: Optional[Path] = None) -> int:
    """tokens_in_window, restricted to cost_ledger rows whose session_id is in `session_ids`: the per-session
    token_budget_4h gate (one karakos-host key = one id list). Capped at SESSION_IDS_MAX ids (the first ones
    given). An empty list, no ledger or an unreadable one returns 0 (fails open: an unknown session is
    never held)."""
    ids = [str(i) for i in (session_ids or []) if i][:SESSION_IDS_MAX]
    if not ids:
        return 0
    conn = connect_ro(path)
    if conn is None:
        return 0
    try:
        ph = ",".join("?" for _ in ids)
        row = conn.execute(
            "SELECT COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens), 0)"
            f" FROM cost_ledger WHERE ts >= ? AND session_id IN ({ph})",
            (_utc(time.time() - float(window_sec)), *ids)).fetchone()
        return int(row[0] or 0)
    finally:
        conn.close()


def cost_in_window(agents: list[str], start: str, end: str, path: Optional[Path] = None) -> Optional[float]:
    """USD for the given agents between two UTC 'YYYY-MM-DD HH:MM:SS' strings,
    or None when this host has no ledger."""
    conn = connect_ro(path)
    if conn is None:
        return None
    try:
        ph = ",".join("?" for _ in agents)
        row = conn.execute(
            f"SELECT SUM(cost_usd) FROM cost_ledger WHERE agent IN ({ph}) AND ts >= ? AND ts <= ?",
            (*agents, start, end)).fetchone()
        return float(row[0] or 0.0)
    finally:
        conn.close()


GROUPS = {"agent": "agent", "model": "COALESCE(model, '?')", "host": "host"}


def summarize(since: str, by: str = "agent", until: Optional[str] = None,
              path: Optional[Path] = None) -> list[dict]:
    """Rows of {key, requests, cost_usd, input, output, cache_read, cache_write, pct}
    grouped by agent|model|host since a UTC timestamp string, biggest first. pct is the
    percent of the weekly limit, computed per model (row_pct) and summed per key."""
    if by not in GROUPS:
        raise ValueError(f"by must be one of {sorted(GROUPS)}")
    conn = connect_ro(path)
    if conn is None:
        return []
    try:
        sql = (f"SELECT {GROUPS[by]} AS k, model, COUNT(*) n, SUM(cost_usd) c, SUM(input_tokens) i,"
               " SUM(output_tokens) o, SUM(cache_read_tokens) cr, SUM(cache_write_tokens) cw"
               " FROM cost_ledger WHERE ts >= ?")
        params: list = [since]
        if until:
            sql += " AND ts < ?"
            params.append(until)
        sql += " GROUP BY k, model"
        merged: dict = {}
        for r in conn.execute(sql, params):
            c, i, o, cr, cw = r["c"] or 0.0, r["i"] or 0, r["o"] or 0, r["cr"] or 0, r["cw"] or 0
            row = merged.setdefault(r["k"], {"key": r["k"], "requests": 0, "cost_usd": 0.0, "input": 0,
                                             "output": 0, "cache_read": 0, "cache_write": 0, "pct": 0.0})
            row["requests"] += r["n"]
            row["cost_usd"] += c
            row["input"] += i
            row["output"] += o
            row["cache_read"] += cr
            row["cache_write"] += cw
            row["pct"] += row_pct(r["model"], i, o, cr, cw, c)
        return sorted(merged.values(), key=lambda x: x["cost_usd"], reverse=True)
    finally:
        conn.close()


def daily(days: int, agent: Optional[str] = None, path: Optional[Path] = None) -> list[dict]:
    conn = connect_ro(path)
    if conn is None:
        return []
    try:
        sql = ("SELECT date(ts) day, agent, COUNT(*) n, SUM(cost_usd) c, SUM(input_tokens) i,"
               " SUM(output_tokens) o FROM cost_ledger WHERE ts >= ?")
        params: list = [_utc(time.time() - days * 86400)]
        if agent:
            sql += " AND agent = ?"
            params.append(agent)
        sql += " GROUP BY day, agent ORDER BY day DESC, c DESC"
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def status(path: Optional[Path] = None) -> dict:
    conn = connect_ro(path)
    if conn is None:
        return {"total_events": 0, "total_cost": 0.0, "first": None, "last": None}
    try:
        r = conn.execute("SELECT COUNT(*) n, SUM(cost_usd) c, MIN(ts) a, MAX(ts) b FROM cost_ledger").fetchone()
        return {"total_events": r["n"] or 0, "total_cost": r["c"] or 0.0, "first": r["a"], "last": r["b"]}
    finally:
        conn.close()


def turns(start: str, end: str, gap_sec: int = 60, path: Optional[Path] = None) -> list[dict]:
    """Per-request ledger rows folded into "turns": consecutive requests of one agent
    less than `gap_sec` apart become one entry (cost and tokens summed, created_at =
    the last request). Shape matches what the daily report used to read from
    cost_events: agent, cost_delta, input_tokens, output_tokens, duration_ms, created_at."""
    conn = connect_ro(path)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT agent, ts, cost_usd, input_tokens + cache_read_tokens + cache_write_tokens AS i,"
            " output_tokens AS o FROM cost_ledger WHERE ts >= ? AND ts < ? ORDER BY agent, ts",
            (start, end)).fetchall()
    finally:
        conn.close()
    out: list[dict] = []
    last_ts: dict[str, datetime] = {}
    for r in rows:
        t = datetime.strptime(r["ts"], "%Y-%m-%d %H:%M:%S")
        cur = out[-1] if out and out[-1]["agent"] == r["agent"] else None
        if cur is not None and (t - last_ts[r["agent"]]).total_seconds() < gap_sec:
            cur["cost_delta"] += r["cost_usd"]
            cur["input_tokens"] += r["i"]
            cur["output_tokens"] += r["o"]
            cur["duration_ms"] = int((t - cur["_start"]).total_seconds() * 1000)
            cur["created_at"] = r["ts"]
        else:
            out.append({"agent": r["agent"], "cost_delta": r["cost_usd"], "input_tokens": r["i"],
                        "output_tokens": r["o"], "duration_ms": 0, "created_at": r["ts"], "_start": t})
        last_ts[r["agent"]] = t
    for t in out:
        t.pop("_start", None)
    return out


def session_cost(agent: str, session_id: Optional[str], path: Optional[Path] = None) -> float:
    """USD one agent has spent in one Claude session (0.0 without a ledger or session id)."""
    conn = connect_ro(path)
    if conn is None or not session_id:
        return 0.0
    try:
        row = conn.execute("SELECT SUM(cost_usd) FROM cost_ledger WHERE agent = ? AND session_id = ?",
                           (agent, session_id)).fetchone()
        return float(row[0] or 0.0)
    finally:
        conn.close()
