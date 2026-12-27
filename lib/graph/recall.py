"""Ranked recall over the graph, plus legacy_blend for 4.4 parity checks."""
import os
import re

import numpy as np

from lib.graph import embed
from lib.graph.schema import has_private_columns
from lib.graph.store import norm, observation_private_sql

DEFAULT_WEIGHTS = {"vec": 0.50, "kw": 0.15, "name": 0.15, "imp": 0.20}
DEFAULT_PROMPT_LIMIT = 40
DEFAULT_PROMPT_MAX_CHARS = 12000
DEFAULT_PROMPT_MIN_SCORE = 0.42
FTS_LIMIT = 50
NAME_OBS_CAP = 500
_TOKEN = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "done", "for", "from", "get", "got",
    "had", "has", "have", "he", "hello", "her", "here", "hey", "hi", "him",
    "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "know",
    "like", "may", "me", "might", "morning", "my", "nice", "night", "no",
    "not", "now", "of", "ok", "okay", "on", "or", "our", "out", "please",
    "re", "say", "she", "should", "so", "some", "sounds", "sure", "tell",
    "thank", "thanks", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "to", "too", "up", "us", "very", "was",
    "we", "well", "were", "what", "when", "where", "which", "who", "whom",
    "why", "will", "with", "would", "yeah", "yep", "yes", "you", "your",
    "afternoon", "evening", "bye", "cheers", "cool", "great", "good",
})


def scan_limit() -> int:
    try:
        return max(1, int(os.environ.get("KARAKOS_RECALL_SCAN_LIMIT", "2000")))
    except ValueError:
        return 2000


def _embed_budget() -> float:
    try:
        return float(os.environ.get("KARAKOS_RECALL_EMBED_BUDGET", "20"))
    except ValueError:
        return 20.0


def parse_weights(spec, base=None) -> dict:
    w = dict(base or DEFAULT_WEIGHTS)
    if isinstance(spec, dict):
        items = spec.items()
    else:
        items = (p.split("=", 1) for p in (spec or "").split(",") if "=" in p)
    for k, v in items:
        k = str(k).strip()
        if k in w:
            try:
                w[k] = max(0.0, float(v))
            except (TypeError, ValueError):
                pass
    return w


def _imp01(v) -> float:
    try:
        return max(0.0, min(1.0, float(v) / 10.0))
    except (TypeError, ValueError):
        return 0.5


def _like(s: str) -> str:
    return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _filters(kinds, domain, entity_id, alias="o", hide_private=False):
    """The WHERE clause every recall path shares. `hide_private` needs a graph
    that has the columns (see has_private_columns)."""
    sql = [f"{alias}.archived_at IS NULL", f"{alias}.superseded_by IS NULL"]
    args = []
    if kinds:
        sql.append(f"{alias}.kind IN ({','.join('?' * len(kinds))})")
        args += list(kinds)
    if domain:
        sql.append(f"{alias}.domain = ?")
        args.append(domain)
    if entity_id is not None:
        sql.append(f"({alias}.entity_id = ? OR {alias}.id IN "
                   "(SELECT observation_id FROM observation_mentions WHERE entity_id = ?))")
        args += [entity_id, entity_id]
    if hide_private:
        sql.append(f"NOT {observation_private_sql(alias)}")
    return " AND ".join(sql), args


def _private_ids(conn, ids) -> set:
    """Which of these observation ids are effectively private."""
    ids, found = list(ids), set()
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        found.update(r[0] for r in conn.execute(
            f"SELECT o.id FROM observations o WHERE o.id IN ({','.join('?' * len(chunk))}) "
            f"AND {observation_private_sql('o')}", chunk))
    return found


def _row(r, signals, score, private=False):
    """`private` is the effective flag, not the row's own."""
    return {"private": private, "id": r["id"], "kind": r["kind"], "subkind": r["subkind"],
            "content": r["content"], "entity_id": r["entity_id"],
            "importance": r["importance"], "domain": r["domain"], "agent": r["agent"],
            "created_at": r["created_at"], "score": round(score, 4),
            "signals": {k: (None if v is None else round(v, 4)) for k, v in signals.items()}}


def _name_matches(conn, query, hide_private=False, tokens=None):
    """{entity_id: signal} from exact 1-4 word spans (1.0) and long-token contains (0.6)."""
    own = " AND private = 0" if hide_private else ""
    joined = " AND e.private = 0" if hide_private else ""
    words = norm(query).split() if tokens is None else [w.lower() for w in tokens]
    spans = {" ".join(words[i:i + n]) for n in range(1, 5) for i in range(len(words) - n + 1)}
    hits = {}
    for s in spans:
        for r in conn.execute("SELECT id FROM entities WHERE name_norm=? AND archived_at IS NULL"
                              + own, (s,)):
            hits[r["id"]] = 1.0
        for r in conn.execute("SELECT a.entity_id id FROM entity_aliases a JOIN entities e "
                              "ON e.id=a.entity_id WHERE a.alias_norm=? AND e.archived_at IS NULL"
                              + joined, (s,)):
            hits[r["id"]] = 1.0
    for t in {w for w in words if len(w) >= 4}:
        for r in conn.execute("SELECT id FROM entities WHERE name_norm LIKE ? ESCAPE '\\' "
                              "AND archived_at IS NULL" + own, (_like(t),)):
            hits.setdefault(r["id"], 0.6)
    return hits


def recall(store, query, limit=10, kinds=None, entity=None, domain=None,
           mode="auto", weights=None, include_private=False,
           min_score=None, strip_stopwords=False) -> dict:
    """Without include_private, effectively private observations and private
    entities are left out silently, as if they did not exist."""
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        limit = 10
    query = (query or "").strip()
    if isinstance(kinds, str):
        kinds = [kinds]
    wts = parse_weights(weights, parse_weights(os.environ.get("KARAKOS_RECALL_WEIGHTS")))

    raw_tokens = _TOKEN.findall(query)
    if strip_stopwords:
        search_tokens = [t for t in raw_tokens if len(t) >= 2 and t.lower() not in _STOPWORDS]
    else:
        search_tokens = raw_tokens

    with store.read() as conn:
        conn.execute("BEGIN")  # one snapshot for the column check and the queries
        flagged = has_private_columns(conn)
        hide = flagged and not include_private
        mark = flagged and include_private
        entity_id = None
        if entity is not None:
            erow = store._find_entity(conn, entity, include_private=include_private)
            if erow is None:
                return {"mode": "keyword", "reason": "unknown_entity", "results": [],
                        "entities": []}
            entity_id = erow["id"]
        where, fargs = _filters(kinds, domain, entity_id, hide_private=hide)

        if mode == "recent":
            rows = conn.execute(f"SELECT * FROM observations o WHERE {where} "
                                "ORDER BY created_at DESC, id DESC LIMIT ?",
                                (*fargs, limit)).fetchall()
            priv = _private_ids(conn, [r["id"] for r in rows]) if mark else set()
            return {"mode": "recent",
                    "results": [_row(r, {"imp": _imp01(r["importance"])}, 0.0, r["id"] in priv)
                                for r in rows],
                    "entities": []}

        if not query:
            rows = conn.execute(f"SELECT * FROM observations o WHERE {where} "
                                "ORDER BY importance DESC, id DESC LIMIT ?",
                                (*fargs, limit)).fetchall()
            priv = _private_ids(conn, [r["id"] for r in rows]) if mark else set()
            return {"mode": "keyword", "reason": "empty_query",
                    "results": [_row(r, {"imp": _imp01(r["importance"])},
                                     _imp01(r["importance"]), r["id"] in priv) for r in rows],
                    "entities": []}

        if strip_stopwords and not search_tokens and entity_id is None:
            return {"mode": "keyword", "reason": "no_meaningful_tokens",
                    "results": [], "entities": []}

        # --- decide vector availability (ask the DB before the model) ---
        reason = None
        qvec = None
        scan_rows = []
        if mode == "keyword":
            reason = "keyword_requested"
        elif os.environ.get("KARAKOS_SEMANTIC_RECALL", "1").strip().lower() in (
                "0", "false", "no", "off", ""):
            reason = "disabled"
        else:
            scan_rows = conn.execute(
                f"SELECT * FROM observations o WHERE {where} AND embedding IS NOT NULL "
                "ORDER BY importance DESC, id DESC LIMIT ?", (*fargs, scan_limit())).fetchall()
            if not scan_rows:
                reason = "no_embeddings"
            elif not embed.embedder_available():
                reason = "embedder_unavailable"
            else:
                vecs = embed.embed_texts([query], budget_s=_embed_budget())
                qv = embed.decode(vecs[0]) if vecs else None
                if qv is None:
                    reason = "embedder_unavailable"
                else:
                    qvec = qv

        cand = {r["id"]: r for r in scan_rows} if qvec is not None else {}

        # --- FTS ---
        kw_raw = {}
        tokens = search_tokens
        if tokens:
            match = " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)
            try:
                for r in conn.execute(
                        f"SELECT o.*, bm25(observations_fts) AS bm FROM observations_fts "
                        f"JOIN observations o ON o.id = observations_fts.rowid "
                        f"WHERE observations_fts MATCH ? AND {where} ORDER BY bm LIMIT ?",
                        (match, *fargs, FTS_LIMIT)):
                    kw_raw[r["id"]] = -float(r["bm"])
                    cand.setdefault(r["id"], r)
            except Exception:
                kw_raw = {}
        kw = {}
        if kw_raw:
            lo, hi = min(kw_raw.values()), max(kw_raw.values())
            for i, v in kw_raw.items():
                kw[i] = 1.0 if hi == lo else (v - lo) / (hi - lo)
        elif query and not strip_stopwords:
            # substring floor (the 1.x behaviour) when FTS finds nothing
            for r in conn.execute(f"SELECT * FROM observations o WHERE {where} AND "
                                  "content LIKE ? ESCAPE '\\' ORDER BY importance DESC LIMIT ?",
                                  (*fargs, _like(query), FTS_LIMIT)):
                kw[r["id"]] = 0.5
                cand.setdefault(r["id"], r)

        # --- entity names ---
        ent_hits = _name_matches(conn, query, hide_private=hide,
                                 tokens=search_tokens if strip_stopwords else None)
        name_sig = {}
        for eid, sig in ent_hits.items():
            for r in conn.execute(
                    f"SELECT * FROM observations o WHERE {where} AND (o.entity_id = ? OR o.id IN "
                    "(SELECT observation_id FROM observation_mentions WHERE entity_id = ?)) "
                    "ORDER BY importance DESC LIMIT ?", (*fargs, eid, eid, NAME_OBS_CAP)):
                name_sig[r["id"]] = max(name_sig.get(r["id"], 0.0), sig)
                cand.setdefault(r["id"], r)
        ents = []
        for eid, sig in sorted(ent_hits.items(), key=lambda x: -x[1])[:5]:
            e = conn.execute("SELECT id, name, kind, summary FROM entities WHERE id=?",
                             (eid,)).fetchone()
            ents.append({**dict(e), "signal": sig})
        priv = _private_ids(conn, cand) if mark else set()

    # --- score ---
    scored = []
    for i, r in cand.items():
        sig = {"vec": None, "kw": kw.get(i, 0.0), "name": name_sig.get(i, 0.0),
               "imp": _imp01(r["importance"])}
        if qvec is not None:
            v = embed.decode(r["embedding"])
            if v is not None:
                sig["vec"] = (embed.cosine(qvec, v) + 1.0) / 2.0
        present = {k: wts[k] for k, v in sig.items() if v is not None}
        total = sum(present.values())
        score = sum(wts[k] * sig[k] for k in present) / total if total > 0 else 0.0
        if min_score is not None and score < min_score:
            continue
        try:
            imp = float(r["importance"])
        except (TypeError, ValueError):
            imp = 0.0
        scored.append((score, imp, i, _row(r, sig, score, i in priv)))
    scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
    out = {"mode": "hybrid" if qvec is not None else "keyword",
           "results": [t[3] for t in scored[:limit]], "entities": ents}
    if qvec is None:
        out["reason"] = reason or "embedder_unavailable"
    return out


def _prompt_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def render_recall_block(results, max_chars: int) -> str:
    """Format recall results into the hook injection block under max_chars."""
    lines = []
    total = 0
    for r in results:
        text = " ".join(str(r.get("content") or "").split())
        subject = r.get("subject") or r.get("subkind") or r.get("domain") or "note"
        tag = f"{r.get('kind')}, private" if r.get("private") else r.get("kind")
        line = f"- [{tag}] {subject}: {text}"
        if total + len(line) + 1 > max_chars:
            room = max_chars - total - 1
            if room > 40 and not lines:
                lines.append(line[:room].rstrip())
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def _attach_subjects_and_places(store, results, include_private=False):
    """Attach owning entity name (`subject`) and dot index (`place`) read-only."""
    if not results:
        return []
    ids = {r["entity_id"] for r in results if r.get("entity_id") is not None}
    names = {}
    places = {}
    if ids:
        with store.read() as conn:
            conn.execute("BEGIN")
            flagged = has_private_columns(conn)
            hide = flagged and not include_private
            where, args = _filters(None, None, None, hide_private=hide)
            ph = ",".join("?" * len(ids))
            id_list = list(ids)
            for row in conn.execute(
                    f"SELECT id, name FROM entities WHERE id IN ({ph})", id_list):
                names[row["id"]] = row["name"]
            for eid in id_list:
                obs_rows = conn.execute(
                    f"SELECT o.id FROM observations o WHERE {where} AND o.entity_id = ? "
                    "ORDER BY o.created_at DESC, o.id DESC",
                    (*args, eid)).fetchall()
                for idx, orow in enumerate(obs_rows):
                    places[(eid, orow["id"])] = idx
    out = []
    for r in results:
        eid = r.get("entity_id")
        out.append({
            **r,
            "subject": names.get(eid) if eid is not None else None,
            "place": places.get((eid, r["id"])) if eid is not None else None,
        })
    return out


def recall_for_prompt(store, message: str, *, limit=None, max_chars=None,
                      mode: str = "keyword", include_private: bool = False,
                      min_score=None) -> dict:
    """Shared recall entry point for both inject-recall.py and /graph/recall-preview.

    Reads only: writes nothing and does not update any use/last_seen counter.
    Uses relevance cut-off (`min_score`) with safety ceilings of 40 facts and
    12,000 characters unless KARAKOS_RECALL_LIMIT / KARAKOS_RECALL_MAX_CHARS
    are set (or explicit overrides are passed).
    """
    eff_limit = (DEFAULT_PROMPT_LIMIT if limit is None else max(1, min(int(limit), 100)))
    if limit is None:
        eff_limit = max(1, min(_prompt_int_env("KARAKOS_RECALL_LIMIT", DEFAULT_PROMPT_LIMIT), 100))
    eff_max_chars = (DEFAULT_PROMPT_MAX_CHARS if max_chars is None else max(1, int(max_chars)))
    if max_chars is None:
        eff_max_chars = _prompt_int_env("KARAKOS_RECALL_MAX_CHARS", DEFAULT_PROMPT_MAX_CHARS)
    eff_min_score = DEFAULT_PROMPT_MIN_SCORE if min_score is None else float(min_score)

    res = recall(
        store,
        message,
        limit=eff_limit,
        mode=mode,
        include_private=include_private,
        min_score=eff_min_score,
        strip_stopwords=True,
    )
    enriched = _attach_subjects_and_places(
        store, res.get("results", []), include_private=include_private
    )
    # Trim results to match the exact character ceiling used for rendering
    kept = []
    total = 0
    for r in enriched:
        text = " ".join(str(r.get("content") or "").split())
        subject = r.get("subject") or r.get("subkind") or r.get("domain") or "note"
        tag = f"{r.get('kind')}, private" if r.get("private") else r.get("kind")
        line = f"- [{tag}] {subject}: {text}"
        if total + len(line) + 1 > eff_max_chars:
            if not kept and eff_max_chars - total - 1 > 40:
                kept.append(r)
            break
        kept.append(r)
        total += len(line) + 1
    rendered = render_recall_block(enriched, eff_max_chars)
    out = {
        "mode": res.get("mode", "keyword"),
        "results": kept,
        "entities": res.get("entities", []),
        "rendered": rendered,
        "min_score": eff_min_score,
        "limit": eff_limit,
        "max_chars": eff_max_chars,
    }
    if "reason" in res:
        out["reason"] = res["reason"]
    return out


def top_facts(store, agent="", limit=50, include_private=False) -> list:
    """Top-N live `fact` observations by importance (newest first on ties), for
    spawn-time injection. Shared facts (no agent) plus the agent's own. Never
    loads a model."""
    limit = max(1, min(int(limit), 200))
    agent_sql = "AND (o.agent IS NULL OR o.agent = '' OR o.agent = ?)" if agent else ""
    with store.read() as conn:
        conn.execute("BEGIN")
        flagged = has_private_columns(conn)
        where, args = _filters(["fact"], None, None,
                               hide_private=flagged and not include_private)
        rows = conn.execute(
            f"SELECT o.id, o.content, o.domain, e.name AS subject FROM observations o "
            f"LEFT JOIN entities e ON e.id = o.entity_id WHERE {where} {agent_sql} "
            "ORDER BY o.importance DESC, o.id DESC LIMIT ?",
            (*args, *([agent] if agent else []), limit)).fetchall()
        priv = (_private_ids(conn, [r["id"] for r in rows])
                if flagged and include_private else set())
    return [{"content": r["content"], "domain": r["domain"], "subject": r["subject"],
             "private": r["id"] in priv} for r in rows]


def legacy_blend(store, query, limit=10) -> dict:
    """1.x episode recall: 0.75 * vec01 + 0.25 * importance/10; LIKE fallback."""
    limit = max(1, min(int(limit), 100))
    query = (query or "").strip()
    base = "kind='episode' AND archived_at IS NULL"

    def keyword(conn, reason):
        rows = conn.execute(f"SELECT id, content, importance, created_at FROM observations "
                            f"WHERE {base} AND content LIKE ? ORDER BY importance DESC LIMIT ?",
                            (f"%{query}%", limit)).fetchall()
        return {"mode": "keyword", "reason": reason,
                "episodes": [{"id": r["id"], "summary": r["content"],
                              "importance": r["importance"], "created_at": r["created_at"]}
                             for r in rows]}

    with store.read() as conn:
        if not query:
            return keyword(conn, "empty_query")
        if os.environ.get("KARAKOS_SEMANTIC_RECALL", "1").strip().lower() in (
                "0", "false", "no", "off", ""):
            return keyword(conn, "disabled")
        rows = conn.execute(f"SELECT id, content, importance, created_at, embedding "
                            f"FROM observations WHERE {base} AND embedding IS NOT NULL "
                            "ORDER BY importance DESC LIMIT ?", (scan_limit(),)).fetchall()
        if not rows:
            return keyword(conn, "no_embeddings")
        vecs = embed.embed_texts([query], budget_s=_embed_budget())
        qv = embed.decode(vecs[0]) if vecs else None
        if qv is None:
            return keyword(conn, "embedder_unavailable")
        scored = []
        for r in rows:
            v = embed.decode(r["embedding"])
            if v is None:
                continue
            cos = embed.cosine(qv, v)
            scored.append({"id": r["id"], "summary": r["content"],
                           "importance": r["importance"], "created_at": r["created_at"],
                           "similarity": round(cos, 4),
                           "score": round(0.75 * ((cos + 1.0) / 2.0)
                                          + 0.25 * _imp01(r["importance"]), 4),
                           "match": "semantic"})
        if not scored:
            return keyword(conn, "no_usable_embeddings")
        seen = {e["id"] for e in scored}
        for r in conn.execute(f"SELECT id, content, importance, created_at FROM observations "
                              f"WHERE {base} AND embedding IS NULL AND content LIKE ? "
                              "ORDER BY importance DESC LIMIT ?", (f"%{query}%", limit)):
            if r["id"] in seen:
                continue
            scored.append({"id": r["id"], "summary": r["content"],
                           "importance": r["importance"], "created_at": r["created_at"],
                           "similarity": None,
                           "score": round(0.75 * 0.75 + 0.25 * _imp01(r["importance"]), 4),
                           "match": "keyword"})
        scored.sort(key=lambda e: (e["score"], float(e["importance"] or 0)), reverse=True)
        return {"episodes": scored[:limit], "mode": "semantic", "scanned": len(rows)}
