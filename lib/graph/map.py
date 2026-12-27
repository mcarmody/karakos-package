"""The memory map (GET /graph/map) and the recall preview
(POST /graph/recall-preview). See docs/graph-browse-api.md.

Positions are worked out here, from the entity ids, a *slot size* per entity and
the links, so the same graph always draws the same way. The slot size steps up
only when an entity's fact count grows by about half, so adding a fact usually
moves nothing. Only the layout is cached, under exactly those three inputs;
names, counts and privacy are read fresh on every request.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from pathlib import Path

import numpy as np

from lib.graph.recall import recall_for_prompt
from lib.graph.schema import GraphNotInitialised, has_private_columns
from lib.graph.store import edge_private_sql, observation_private_sql, open_graph

NOT_INITIALISED = "memory graph is not initialised; run: karakos migrate"
MAX_ENTITIES = 3000
LATEST_PER_ENTITY = 5
MESSAGE_MAX = 2000

# Entity kinds are free text. A kind that is not listed counts as Things.
KIND_GROUPS = {
    **dict.fromkeys(("person", "people", "agent", "npc", "faction", "family",
                     "contact", "pet"), "People"),
    **dict.fromkeys(("project", "concept", "campaign", "task", "topic", "event",
                     "hobby", "goal", "plan"), "Work"),
    **dict.fromkeys(("service", "device", "account", "plant", "thing", "item", "tool",
                     "software", "vehicle", "food", "recipe"), "Things"),
    **dict.fromkeys(("organization", "organisation", "org", "location", "place", "room",
                     "city", "home", "building", "venue", "business", "school",
                     "store"), "Places"),
}

# layout, in world units
_GAP = 5.0            # wanted space between two discs
_GOLDEN = math.pi * (3.0 - math.sqrt(5.0))
_ITERATIONS = 100
_PACK = 1.2            # how much wider than solid the discs are spread

_CACHE_LOCK = threading.Lock()
_LAYOUTS: dict[str, np.ndarray] = {}
_LAYOUT_KEEP = 4      # shared view, owner view and their predecessors


def group_of(kind) -> str:
    return KIND_GROUPS.get(str(kind or "").strip().casefold(), "Things")


def disc_radius(facts: int) -> float:
    """World radius of an entity disc. dashboard/app/memory/mapEngine.ts agrees."""
    return 1.9 * math.sqrt(max(0, int(facts)) + 1) + 1.5


def _slot_radius(facts: int) -> float:
    """The room kept for a disc: the radius at the top of its fact-count step."""
    step = math.ceil(math.log(facts + 1, 1.6) - 1e-9)
    return disc_radius(max(facts, math.ceil(1.6 ** step) - 1))


# -- layout -----------------------------------------------------------------

def _near_pairs(pos, r, margin):
    """(a, b) index pairs, a != b and each pair once, whose discs are within
    `margin` of the wanted gap. Ordinary discs are found on a grid; the few
    large ones are compared with everything."""
    n = len(r)
    big = r > max(float(np.quantile(r, 0.97)), 1.0)
    small = np.flatnonzero(~big)
    cell = 2 * float(r[small].max()) + _GAP + margin
    cx = np.floor(pos[small, 0] / cell).astype(np.int64)
    cy = np.floor(pos[small, 1] / cell).astype(np.int64)
    key = (cx << 32) + cy
    order = np.argsort(key, kind="stable")
    key, ids = key[order], small[order]
    out_a, out_b = [], []
    # its own cell and the four neighbours "after" it, so no pair comes twice
    for dx, dy in ((0, 0), (0, 1), (1, -1), (1, 0), (1, 1)):
        want = key + (dx << 32) + dy
        lo = np.searchsorted(key, want, side="left")
        hi = np.searchsorted(key, want, side="right")
        if dx == 0 and dy == 0:
            lo = np.arange(1, len(key) + 1)
        counts = np.maximum(hi - lo, 0)
        total = int(counts.sum())
        if total:
            out_a.append(np.repeat(ids, counts))
            out_b.append(ids[np.repeat(lo, counts) + np.arange(total)
                             - np.repeat(np.cumsum(counts) - counts, counts)])
    for i in np.flatnonzero(big):
        others = np.flatnonzero(~big | (np.arange(n) > i))
        out_a.append(np.full(len(others), i))
        out_b.append(others)
    if not out_a:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty
    a, b = np.concatenate(out_a), np.concatenate(out_b)
    d = pos[a] - pos[b]
    close = d[:, 0] ** 2 + d[:, 1] ** 2 < (r[a] + r[b] + _GAP + margin) ** 2
    return a[close], b[close]


def _scatter(n, index, values):
    """Sum of the (m, 2) `values` per row of an (n, 2) array."""
    return np.column_stack((np.bincount(index, values[:, 0], n),
                            np.bincount(index, values[:, 1], n)))


def _separate(pos, r, a, b, ids):
    """One relaxation step over the pairs; returns the worst shortfall against
    the wanted gap."""
    if not len(a):
        return 0.0
    d = pos[b] - pos[a]
    dist = np.hypot(d[:, 0], d[:, 1])
    short = r[a] + r[b] + _GAP - dist
    hit = short > 0
    if not hit.any():
        return 0.0
    a, b, d, dist, short = a[hit], b[hit], d[hit], dist[hit], short[hit]
    same = dist < 1e-6
    if same.any():          # exactly on top: part them in a direction set by the ids
        angle = (ids[a[same]] * 31 + ids[b[same]]) * _GOLDEN
        d[same] = np.column_stack((np.cos(angle), np.sin(angle)))
        dist[same] = 1.0
    push = d / dist[:, None] * short[:, None]
    # the small disc gives way, so hubs stay where they are
    share = (r[b] ** 2 / (r[a] ** 2 + r[b] ** 2))[:, None]
    n = len(pos)
    move = _scatter(n, a, -push * share) + _scatter(n, b, push * (1.0 - share))
    crowd = np.bincount(a, minlength=n) + np.bincount(b, minlength=n)
    pos += move / np.maximum(crowd ** 0.25, 1.0)[:, None]
    return float(short.max())


def _move_clear(pos, r):
    """The guarantee: any disc still touching another goes to the nearest free
    place around it, the smaller of each pair first."""
    a, b = _near_pairs(pos, r, 0.0)
    touching = np.hypot(*(pos[a] - pos[b]).T) < r[a] + r[b] + 0.5
    movers = np.unique(np.where(r[a] <= r[b], a, b)[touching])
    placed = np.ones(len(r), dtype=bool)
    placed[movers] = False
    for i in movers[np.argsort(-r[movers], kind="stable")]:
        others = pos[placed]
        clear = r[placed] + r[i] + 0.5
        spot, turn = pos[i].copy(), 0
        while np.any(np.hypot(*(others - spot).T) < clear):
            turn += 1
            reach = 1.5 * math.sqrt(turn) * max(2.0, r[i] / 3)
            spot = pos[i] + reach * np.array((math.cos(turn * _GOLDEN),
                                              math.sin(turn * _GOLDEN)))
        pos[i] = spot
        placed[i] = True


def _even_out(pos, r, loose):
    """Keep every disc's direction from the centre and the order of the
    distances, but choose the distances so that the area is filled evenly:
    linked entities stay together, nothing is heaped in the middle, and loose
    entities go to the rim."""
    pos = pos - (pos[~loose].mean(axis=0) if (~loose).any() else 0.0)
    order = np.lexsort((np.hypot(pos[:, 0], pos[:, 1]), loose))
    area = (r[order] + _GAP * 0.75) ** 2
    dist = np.empty(len(r))
    dist[order] = _PACK * np.sqrt(np.cumsum(area) - area / 2.0)
    angle = np.arctan2(pos[:, 1], pos[:, 0])
    return np.column_stack((dist * np.cos(angle), dist * np.sin(angle)))


def _layout(ids: np.ndarray, r: np.ndarray, links) -> np.ndarray:
    """(n, 2) positions in which no two discs of radius `r` overlap. `ids` is
    ascending; `links` are (index, index)."""
    n = len(ids)
    if n < 2:
        return np.zeros((n, 2))
    angle = ids * _GOLDEN                       # a start that depends on the id only
    dist = np.sqrt(1.0 + (ids % 8192))
    pos = np.column_stack((dist * np.cos(angle), dist * np.sin(angle)))
    ends = np.array(links, dtype=np.int64).reshape(-1, 2)
    p, q = ends[:, 0], ends[:, 1]
    degree = np.bincount(ends.ravel(), minlength=n).astype(float)
    loose = degree == 0
    for _ in range(3):                          # linked entities turn toward each other
        total = _scatter(n, p, pos[q]) + _scatter(n, q, pos[p])
        mean = total / np.maximum(degree, 1.0)[:, None]
        pos = np.where(loose[:, None], pos, 0.6 * pos + 0.4 * mean)
    pos = _even_out(pos, r, loose)

    margin = 8.0
    built = None
    for step in range(_ITERATIONS):
        heat = max(0.0, 1.0 - step / (_ITERATIONS * 0.4))   # later steps only part discs
        if heat and len(ends):
            d = pos[q] - pos[p]
            length = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-6)
            stretch = np.maximum(length - (r[p] + r[q] + 2 * _GAP), 0.0)
            # a long link pulls no harder than a middling one, or dense graphs heap up
            pull = d * (np.minimum(stretch, 80.0) / length * 0.04 * heat)[:, None]
            pos += _scatter(n, p, pull / degree[p][:, None]) \
                + _scatter(n, q, -pull / degree[q][:, None])
        if built is None or np.abs(pos - built).max() > margin / 2:
            a, b = _near_pairs(pos, r, margin)
            built = pos.copy()
        if _separate(pos, r, a, b, ids) < _GAP * 0.6 and not heat:
            break
    _move_clear(pos, r)
    pos -= (pos.min(axis=0) + pos.max(axis=0)) / 2.0
    # a handful of discs gets more room, or the links between them cannot be seen;
    # growing every distance by one factor keeps them apart
    pos *= 1.0 + max(0.0, 1.0 - n / 40.0)
    return pos


def _cached_layout(ids, r, links) -> np.ndarray:
    ids_a, r_a = np.array(ids, dtype=np.int64), np.array(r, dtype=float)
    key = hashlib.sha256(ids_a.tobytes() + r_a.tobytes()
                         + np.array(links, dtype=np.int64).tobytes()).hexdigest()
    with _CACHE_LOCK:       # also: two requests never lay the same graph out twice
        if key not in _LAYOUTS:
            _LAYOUTS[key] = _layout(ids_a, r_a, links)
            while len(_LAYOUTS) > _LAYOUT_KEEP:
                _LAYOUTS.pop(next(iter(_LAYOUTS)))
        return _LAYOUTS[key]


def clear_cache() -> None:
    with _CACHE_LOCK:
        _LAYOUTS.clear()


# -- the map ----------------------------------------------------------------

def build_map(store, *, include_private: bool = False,
              max_entities: int = MAX_ENTITIES) -> dict:
    """Without include_private, private facts, entities and edges are absent,
    and no count includes them. A fact belongs to the entity it is about and to
    every entity it mentions, as in GET /graph/observations?entity=."""
    with store.read_ro() as conn:
        conn.execute("BEGIN")
        hide = has_private_columns(conn) and not include_private
        e_where = "e.archived_at IS NULL" + (" AND e.private = 0" if hide else "")
        o_where = "o.archived_at IS NULL AND o.superseded_by IS NULL" + (
            f" AND NOT {observation_private_sql('o')}" if hide else "")

        entities = {r["id"]: (r["name"], r["kind"]) for r in conn.execute(
            f"SELECT e.id, e.name, e.kind FROM entities e WHERE {e_where}")}
        total_facts = conn.execute(
            f"SELECT COUNT(*) FROM observations o WHERE {o_where}").fetchone()[0]
        counts: dict[int, int] = {}
        latest: dict[int, list] = {}
        for r in conn.execute(                      # newest written first
                f"SELECT o.entity_id AS e, o.id AS o, o.created_at AS at "
                f"FROM observations o WHERE {o_where} AND o.entity_id IS NOT NULL UNION "
                f"SELECT m.entity_id, o.id, o.created_at FROM observations o "
                f"JOIN observation_mentions m ON m.observation_id = o.id WHERE {o_where} "
                "ORDER BY 2 DESC"):
            eid = r["e"]
            counts[eid] = counts.get(eid, 0) + 1
            if len(latest.setdefault(eid, [])) < LATEST_PER_ENTITY and r["at"]:
                latest[eid].append(r["at"])

        kept = sorted(entities, key=lambda i: (-counts.get(i, 0), i))[:max_entities]
        kept.sort()
        index = {eid: n for n, eid in enumerate(kept)}

        weights: dict[tuple[int, int], float] = {}
        ed_where = "1=1" + (f" AND NOT {edge_private_sql('ed')}" if hide else "")
        for r in conn.execute(
                f"SELECT ed.src_id, ed.dst_id, ed.weight FROM edges ed WHERE {ed_where}"):
            a, b = r["src_id"], r["dst_id"]
            if a != b and a in index and b in index:
                pair = (min(a, b), max(a, b))
                weights[pair] = weights.get(pair, 0.0) + float(r["weight"] or 1.0)

    links = sorted(weights)
    facts = [counts.get(i, 0) for i in kept]
    pos = _cached_layout(kept, [_slot_radius(f) for f in facts],
                         [(index[a], index[b]) for a, b in links]) if kept else []
    return {
        "entities": [{
            "id": eid, "name": entities[eid][0], "kind": entities[eid][1],
            "group": group_of(entities[eid][1]), "facts": facts[n],
            "radius": round(disc_radius(facts[n]), 2),
            "x": round(float(pos[n][0]), 2), "y": round(float(pos[n][1]), 2),
            "latest": latest.get(eid, []),
        } for n, eid in enumerate(kept)],
        "links": [{"source": a, "target": b, "weight": round(weights[(a, b)], 3)}
                  for a, b in links],
        "total_entities": len(entities),
        "total_facts": total_facts,
        "omitted": len(entities) - len(kept),
    }


# -- request handlers -------------------------------------------------------

def _flag(value) -> bool:
    return value is True or str(value or "").strip().lower() in ("1", "true", "yes")


def handle_map(query, data_dir):
    """(status, body) for GET /graph/map. Shared view unless include_private=1."""
    try:
        store = open_graph(data_dir, create=False)
        return 200, build_map(store, include_private=_flag((query or {}).get("include_private")))
    except GraphNotInitialised:
        return 503, {"error": "graph_not_initialised", "detail": NOT_INITIALISED}


def _recall_overridden(data_dir) -> bool:
    """The hook takes an operator's recall source instead of the graph."""
    return bool(os.environ.get("KARAKOS_RECALL_SOURCE")) or \
        (Path(data_dir).parent / "config" / "recall-source").exists()


def handle_recall_preview(payload, data_dir):
    """(status, body) for POST /graph/recall-preview: what recall_for_prompt,
    the hook's own function, returns for `message`. Writes nothing."""
    body = payload if isinstance(payload, dict) else {}
    message = body.get("message")
    if not isinstance(message, str):
        return 400, {"error": "bad_request", "detail": "message must be a string"}
    if len(message) > MESSAGE_MAX:
        return 400, {"error": "bad_request",
                     "detail": f"message is too long (max {MESSAGE_MAX} characters)"}
    try:
        store = open_graph(data_dir, create=False)
        if _recall_overridden(data_dir):
            return 200, {"override": True, "results": [], "rendered": ""}
        return 200, recall_for_prompt(
            store, message, include_private=_flag(body.get("include_private")))
    except GraphNotInitialised:
        return 503, {"error": "graph_not_initialised", "detail": NOT_INITIALISED}
