"""Ranked recall over the graph, plus legacy_blend for 4.4 parity checks."""
import math
import os
import re
import sqlite3

import numpy as np

from lib.graph import embed
from lib.graph.schema import has_private_columns
from lib.graph.store import norm, observation_private_sql

DEFAULT_WEIGHTS = {"vec": 0.50, "kw": 0.15, "name": 0.15, "imp": 0.20}
FTS_LIMIT = 50
NAME_OBS_CAP = 500
_TOKEN = re.compile(r"\w+", re.UNICODE)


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


def _name_matches(conn, query, hide_private=False):
    """{entity_id: signal} from exact 1-4 word spans (1.0) and long-token contains (0.6)."""
    own = " AND private = 0" if hide_private else ""
    joined = " AND e.private = 0" if hide_private else ""
    words = norm(query).split()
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
           mode="auto", weights=None, include_private=False) -> dict:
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
        tokens = _TOKEN.findall(query)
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
        elif query:
            # substring floor (the 1.x behaviour) when FTS finds nothing
            for r in conn.execute(f"SELECT * FROM observations o WHERE {where} AND "
                                  "content LIKE ? ESCAPE '\\' ORDER BY importance DESC LIMIT ?",
                                  (*fargs, _like(query), FTS_LIMIT)):
                kw[r["id"]] = 0.5
                cand.setdefault(r["id"], r)

        # --- entity names ---
        ent_hits = _name_matches(conn, query, hide_private=hide)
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


# -- per-prompt recall --------------------------------------------------------
# One function for the UserPromptSubmit hook and POST /graph/recall-preview.
# A fact's *evidence* is the rarity of the message words it contains plus the
# entities the message names. It is returned when the evidence is a good share
# of the best fact's, and is also strong on its own, is about a named entity, or
# contains every subject word of the message (so a small graph, where no word is
# rare, still answers). Someone or something the message names also brings its
# own strongest facts, however well another part of the message matched: a
# dinner invitation must bring back the guest's allergy. Importance and age are never part of the cut-off, so
# age only changes the order.

PROMPT_LIMIT = 40                # safety ceiling, facts
PROMPT_MAX_CHARS = 12000         # safety ceiling, rendered characters
CUT_FLOOR = 0.75                 # least evidence a fact needs on its own
CUT_RELATIVE = 0.55              # and at least this share of the best fact's
NAME_EXACT = 1.0                 # the message names the entity in full
NAME_PARTIAL = 0.5               # the message uses one word of its name
NAME_SELF = 0.3                  # "I"/"my": a hint about the sender, never enough alone
NAMED_FACTS = 8                  # facts each named entity brings whatever else matched
ORDER_IMPORTANCE = 0.25          # weight of importance (decays with age) in the order
SEMANTIC_MIN = 0.66              # cosine above this adds evidence (full mode only)
MAX_TERMS = 64
FULL_MODE_EMBED_BUDGET_S = 6.0

# Words that carry no subject. A message made only of these (and courtesy
# words) recalls nothing.
_FILLER = frozenset("""
a about actually after again all also am an and any anything are aren around as ask at
awesome back bad be because been before being best better bit but by bye can cannot
cheers could couldn did didn do does doesn doing don done down each even ever every
everyone everything few fine first for from get gets getting give go goes going gone
good got great had has hasn have haven having he hello her here hers hey hi him his how
however if in into is isn it its just keep kind know last later let like little ll lol
look looks lot love made make makes many may maybe me mean might mine more most much
must my need needs never new next nice no none nope not nothing now of off oh ok okay
old on once one only or other our ours out over own perfect please pls pretty put quite
really remind remember right said same say says see seem seems shall she should shouldn
so some someone something soon sorry sound sounds still such sure take tell than thank
thanks that the their theirs them then there these they thing things think this those
though through thx time today tomorrow tonight too two try uh um under until up us use
used very want wants was wasn way we well went were weren what when where whether which
while who whom whose why will with won work worked wouldn would yeah year yep yes
yesterday yet you your yours ve re good morning afternoon evening night day week
great cool happy glad welcome haha hah lovely brilliant wonderful excellent amazing
worries worry problem deal fun fair enough exactly totally agreed alright fine sweet neat
yay oops hmm ah oh mm later soon help
appreciate appreciated cheers goodbye goodnight gn gm ty np yw
""".split())
_COURTESY = frozenset(
    "thanks thank thx ty cheers hi hello hey morning afternoon evening night goodnight "
    "bye goodbye ok okay great cool nice perfect awesome lovely brilliant".split())
_FIRST_PERSON = frozenset({"i", "me", "my", "mine", "we", "our", "us"})
# Entity kinds that are addressed by name in small talk ("thanks <name>").
_ADDRESSED_KINDS = frozenset({"person", "people", "agent", "pet", "contact", "family", "npc"})

# The envelope lib/turn_loop.format_batch puts round each queued message:
# "[time] [#channel (channel N, server N)] Name (id N) (previously X): text".
_ENVELOPE = re.compile(
    r"^\[\d{4}-\d{2}-\d{2}[ T][^\]\n]*\] "
    r"(?:\[[^\]\n]*\bchannel [^\]\n]*\] )?"
    r"(?P<sender>[^\n]*?)(?: \(id \d+\))?(?: \(previously [^)\n]*\))?: ")
_ATTACHMENTS = re.compile(r"^  \[\d+ attachment\(s\) on this message\.")


def strip_envelope(prompt: str):
    """(what people wrote, their names). Channel names, ids, timestamps and
    attachment paths are not things anyone asked about. Text without an
    envelope (a preview, a terminal prompt) comes back unchanged."""
    out, senders, in_attachments = [], [], False
    for line in str(prompt or "").split("\n"):
        m = _ENVELOPE.match(line)
        if m:
            in_attachments = False
            senders.append(m.group("sender").strip())
            line = line[m.end():]
        elif _ATTACHMENTS.match(line):
            in_attachments = True
            continue
        elif in_attachments and line.startswith("  - "):
            continue
        out.append(line)
    return "\n".join(out).strip(), senders


def _words(text) -> list:
    return [w.casefold() for w in _TOKEN.findall(str(text or ""))]


def _entity_names(conn, hide_private):
    """[(entity_id, kind, [words])] for every visible name and alias."""
    own = " AND private = 0" if hide_private else ""
    joined = " AND e.private = 0" if hide_private else ""
    rows = conn.execute(
        "SELECT id, kind, name_norm AS n FROM entities WHERE archived_at IS NULL" + own +
        " UNION ALL SELECT e.id, e.kind, a.alias_norm FROM entity_aliases a "
        "JOIN entities e ON e.id = a.entity_id WHERE e.archived_at IS NULL" + joined)
    return [(r["id"], str(r["kind"] or "").casefold(), _words(r["n"])) for r in rows]


def _named_entities(names, words, senders):
    """({entity_id: weight}, words of a full name, words of any matched name,
    {entity_id: kind}, ids of the entities that are named outright: in full, or
    someone by first name)."""
    text = " " + " ".join(words) + " "
    said = set(words)
    hits, full, used, kinds, outright = {}, set(), set(), {}, set()
    for eid, kind, name in names:
        if not name:
            continue
        weight = 0.0
        if f" {' '.join(name)} " in text and not all(w in _FILLER for w in name):
            weight = NAME_EXACT
            full.update(name)
        elif any(len(w) >= 3 and w not in _FILLER and w in said for w in name):
            weight = NAME_PARTIAL
        if weight:
            used.update(name)
            hits[eid] = max(weight, hits.get(eid, 0.0))
            kinds[eid] = kind
            if weight == NAME_EXACT or (kind in _ADDRESSED_KINDS and len(name[0]) >= 3
                                        and name[0] in said and name[0] not in _FILLER):
                outright.add(eid)
    if said & _FIRST_PERSON:
        for sender in senders:
            mine = _words(sender)
            for eid, kind, name in names:
                if mine and name and (name == mine or name[0] == mine[0]) \
                        and kind in _ADDRESSED_KINDS:
                    hits.setdefault(eid, NAME_SELF)
                    kinds.setdefault(eid, kind)
    return hits, full, used, kinds, outright


def _chunks(items, size=500):
    items = list(items)
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _relevant(conn, body, senders, where, fargs, hide, qvec):
    """({observation_id: evidence}, ids that may pass whatever the floor,
    [ids of the facts of one entity named outright, ...]) for one message."""
    words = _words(body)
    terms = list(dict.fromkeys(
        w for w in words if w not in _FILLER and (len(w) >= 2 or w.isdigit())))
    hits, full_name_words, name_words, kinds, outright = _named_entities(
        _entity_names(conn, hide), words, senders)
    # "thanks <name>" is small talk, not a question about that person.
    if (hits and set(words) & _COURTESY
            and all(w in _FILLER or w in name_words for w in words)
            and all(kinds[e] in _ADDRESSED_KINDS for e in hits)):
        return {}, set(), []
    if not terms and not any(w >= NAME_PARTIAL for w in hits.values()):
        return {}, set(), []

    total = conn.execute(f"SELECT COUNT(*) FROM observations o WHERE {where}",
                         fargs).fetchone()[0]
    if not total:
        return {}, set(), []
    scale = math.log(1 + total / 2.0)
    evidence, names_of = {}, {}
    in_name, matched = {}, {}          # per fact: weight of name words; words found
    subject_terms = [t for t in terms if t not in full_name_words][:MAX_TERMS]
    for term in terms[:MAX_TERMS]:
        try:
            ids = [r[0] for r in conn.execute(
                "SELECT o.id FROM observations_fts JOIN observations o "
                "ON o.id = observations_fts.rowid "
                f"WHERE observations_fts MATCH ? AND {where}",
                ('"' + term.replace('"', '""') + '"', *fargs))]
        except sqlite3.OperationalError:
            continue
        if not ids:
            continue
        weight = min(1.0, math.log(1 + total / (1.0 + len(ids))) / scale)
        for i in ids:
            evidence[i] = evidence.get(i, 0.0) + weight
            if term in full_name_words:
                in_name[i] = in_name.get(i, 0.0) + weight
            else:
                matched[i] = matched.get(i, 0) + 1

    own = {}
    for chunk in _chunks(hits):
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(
                f"SELECT o.id, o.entity_id AS e FROM observations o "
                f"WHERE {where} AND o.entity_id IN ({marks}) UNION "
                f"SELECT o.id, m.entity_id FROM observations o "
                f"JOIN observation_mentions m ON m.observation_id = o.id "
                f"WHERE {where} AND m.entity_id IN ({marks})",
                (*fargs, *chunk, *fargs, *chunk)):
            names_of[r[0]] = max(names_of.get(r[0], 0.0), hits[r[1]])
            if r[1] in outright:
                own.setdefault(r[1], []).append(r[0])
    for i, weight in names_of.items():
        if weight >= NAME_PARTIAL:       # a full name counts once, not per word
            evidence[i] = evidence.get(i, 0.0) - (
                in_name.get(i, 0.0) if weight == NAME_EXACT else 0.0) + weight
        elif i in evidence:          # the sender hint only lifts a word match
            evidence[i] += weight

    if qvec is not None:
        for r in conn.execute(
                f"SELECT o.id, o.embedding FROM observations o WHERE {where} "
                "AND o.embedding IS NOT NULL ORDER BY o.id DESC LIMIT ?",
                (*fargs, scan_limit())):
            v = embed.decode(r["embedding"])
            if v is None:
                continue
            near = embed.cosine(qvec, v)
            if near >= SEMANTIC_MIN:
                evidence[r["id"]] = evidence.get(r["id"], 0.0) + CUT_FLOOR + (near - SEMANTIC_MIN)
    anyway = {i for i, w in names_of.items() if w >= NAME_PARTIAL}
    if subject_terms:
        anyway |= {i for i, n in matched.items() if n == len(subject_terms)}
    return evidence, anyway, list(own.values())


def _line(r) -> str:
    text = " ".join(str(r.get("content") or "").split())
    subject = r.get("subject") or r.get("subkind") or r.get("domain") or "note"
    tag = f"{r.get('kind')}, private" if r.get("private") else r.get("kind")
    return f"- [{tag}] {subject}: {text}"


def _fit(results, max_chars: int):
    """(results that fit, their rendered block). A first line that is too long
    on its own is cut, not dropped."""
    kept, lines, total = [], [], 0
    for r in results:
        line = _line(r)
        if total + len(line) + 1 > max_chars:
            room = max_chars - total - 1
            if room > 40 and not lines:
                kept.append(r)
                lines.append(line[:room].rstrip())
            break
        kept.append(r)
        lines.append(line)
        total += len(line) + 1
    return kept, "\n".join(lines)


def _env_ceiling(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "").strip() or default))
    except ValueError:
        return default


def recall_for_prompt(store, message: str, include_private: bool = False) -> dict:
    """The facts an agent gets for `message`, best first, and the block the
    hook injects (`rendered`). Every fact past the relevance cut-off, up to
    PROMPT_LIMIT facts and PROMPT_MAX_CHARS characters; KARAKOS_RECALL_LIMIT
    and KARAKOS_RECALL_MAX_CHARS replace those ceilings when set.
    KARAKOS_RECALL_HOOK_MODE=full also uses the embedding model. Reads only:
    nothing is written and no fact is marked as used."""
    limit = _env_ceiling("KARAKOS_RECALL_LIMIT", PROMPT_LIMIT)
    max_chars = _env_ceiling("KARAKOS_RECALL_MAX_CHARS", PROMPT_MAX_CHARS)
    body, senders = strip_envelope(message)
    out = {"results": [], "rendered": "", "mode": "keyword",
           "limit": limit, "max_chars": max_chars}
    if not body:
        return out

    qvec = None
    if (os.environ.get("KARAKOS_RECALL_HOOK_MODE", "fast").strip().lower() == "full"
            and any(w not in _FILLER for w in _words(body))
            and embed.embedder_available()):
        vecs = embed.embed_texts([body], budget_s=FULL_MODE_EMBED_BUDGET_S)
        qvec = embed.decode(vecs[0]) if vecs else None
        if qvec is not None:
            out["mode"] = "hybrid"

    with store.read() as conn:
        conn.execute("BEGIN")  # one snapshot for the column check and the queries
        flagged = has_private_columns(conn)
        hide = flagged and not include_private
        where, fargs = _filters(None, None, None, hide_private=hide)
        evidence, anyway, named = _relevant(conn, body, senders, where, fargs, hide, qvec)
        best = max(evidence.values(), default=0.0)
        passing = {i for i, v in evidence.items()
                   if v >= best * CUT_RELATIVE
                   and (v >= CUT_FLOOR or i in anyway)}
        if not passing and not named:
            return out
        order = {}
        for chunk in _chunks(passing.union(*named)):
            for r in conn.execute(
                    "SELECT id, importance, created_at FROM observations WHERE id IN "
                    f"({','.join('?' * len(chunk))})", chunk):
                order[r["id"]] = (evidence[r["id"]] + ORDER_IMPORTANCE * _imp01(r["importance"]),
                                  r["created_at"] or "", r["id"])
        for facts in named:
            passing.update(sorted(facts, key=order.get, reverse=True)[:NAMED_FACTS])
        top = sorted(passing, key=order.get, reverse=True)[:limit]
        marks = ",".join("?" * len(top))
        rows = {r["id"]: r for r in conn.execute(
            f"SELECT * FROM observations WHERE id IN ({marks})", top)}
        private = _private_ids(conn, top) if flagged and include_private else set()
        results = [_row(rows[i], {}, evidence[i] / best, i in private) for i in top]
        _place(conn, results, where, fargs, hide)
    out["results"], out["rendered"] = _fit(results, max_chars)
    return out


def _place(conn, results, where, fargs, hide):
    """Add `subject` (owning entity's name), `map_entity` and `place` (which
    dot of that entity's disc the fact is; 0 is the newest)."""
    pub = " AND e.private = 0" if hide else ""
    ids = [r["id"] for r in results]
    marks = ",".join("?" * len(ids))
    mentioned = {}
    for r in conn.execute(
            "SELECT m.observation_id AS o, m.entity_id AS e FROM observation_mentions m "
            "JOIN entities e ON e.id = m.entity_id WHERE e.archived_at IS NULL "
            f"AND m.observation_id IN ({marks}){pub} ORDER BY m.entity_id", ids):
        mentioned.setdefault(r["o"], r["e"])
    owners = {r["entity_id"] for r in results if r["entity_id"] is not None}
    wanted = owners | set(mentioned.values())
    names, places = {}, {}
    for eid in wanted:
        row = conn.execute(f"SELECT e.name FROM entities e WHERE e.id = ?{pub}",
                           (eid,)).fetchone()
        if row:
            names[eid] = row[0]
        for n, r in enumerate(conn.execute(
                f"SELECT o.id FROM observations o WHERE {where} AND (o.entity_id = ? OR o.id IN "
                "(SELECT observation_id FROM observation_mentions WHERE entity_id = ?)) "
                "ORDER BY o.id DESC", (*fargs, eid, eid))):
            places[(eid, r[0])] = n
    for r in results:
        r.pop("signals", None)
        r["subject"] = names.get(r["entity_id"])
        r["map_entity"] = r["entity_id"] if r["entity_id"] in names else mentioned.get(r["id"])
        r["place"] = places.get((r["map_entity"], r["id"]))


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
