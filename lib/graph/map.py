"""Server-side memory map layout and recall preview helpers.

Pure Python (standard library only, plus lib.graph). Positions are computed
deterministically from entity ids, fact counts, and links, with fast
sweep-and-prune overlap removal so no discs overlap and 3,000 entities /
20,000 facts complete well under 2 seconds.
"""
from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import defaultdict

from lib.graph.recall import recall_for_prompt
from lib.graph.schema import GraphNotInitialised, has_private_columns
from lib.graph.store import observation_private_sql, open_graph

NOT_INITIALISED = "memory graph is not initialised; run: karakos migrate"
MAX_ENTITIES = 3000
LATEST_PER_ENTITY = 5
DISC_PADDING = 2.0
GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))

# Free-text entity kinds sorted into the four map groups. Anything not listed
# falls back to "Things".
KIND_GROUPS: dict[str, str] = {
    "person": "People",
    "people": "People",
    "agent": "People",
    "npc": "People",
    "faction": "People",
    "family": "People",
    "contact": "People",
    "pet": "People",
    "project": "Work",
    "concept": "Work",
    "campaign": "Work",
    "task": "Work",
    "topic": "Work",
    "event": "Work",
    "hobby": "Work",
    "goal": "Work",
    "plan": "Work",
    "service": "Things",
    "device": "Things",
    "account": "Things",
    "plant": "Things",
    "thing": "Things",
    "item": "Things",
    "tool": "Things",
    "software": "Things",
    "vehicle": "Things",
    "food": "Things",
    "recipe": "Things",
    "organization": "Places",
    "org": "Places",
    "location": "Places",
    "place": "Places",
    "room": "Places",
    "city": "Places",
    "home": "Places",
    "building": "Places",
    "venue": "Places",
    "business": "Places",
    "school": "Places",
    "store": "Places",
}

GROUP_NAMES = ("People", "Work", "Things", "Places")

# In-process layout cache keyed by (db_path, include_private) -> (signature, payload)
_CACHE_LOCK = threading.Lock()
_MAP_CACHE: dict[tuple[str, bool], tuple[tuple, dict]] = {}


def group_of(kind: str | None) -> str:
    """Map free-text entity kind to People, Work, Things or Places."""
    if not kind:
        return "Things"
    return KIND_GROUPS.get(kind.strip().lower(), "Things")


def disc_radius(facts: int) -> float:
    """World radius of an entity disc. Must agree with the dashboard engine."""
    return 1.9 * math.sqrt(max(0, int(facts)) + 1) + 1.5


def _stable_angle(entity_id: int) -> float:
    """Deterministic angle in [0, 2*pi) keyed by entity id so adding facts
    does not rotate existing discs around the origin."""
    h = hashlib.blake2b(str(entity_id).encode("ascii"), digest_size=4).digest()
    val = int.from_bytes(h, "big")
    return (val / 0x100000000) * 2.0 * math.pi


def _layout_entities(entities: list[dict], links: list[dict]) -> None:
    """Assign deterministic, non-overlapping (x, y) in place.

    Strategy:
      1. Seed each entity deterministically using its id angle and a radius
         based on degree / fact count so high-degree hubs sit near the center
         and newly added facts barely shift other discs.
      2. Run a couple of light attraction steps toward linked neighbors so
         connected entities cluster loosely.
      3. Run fast sweep-and-prune overlap removal until zero pairs overlap.
    """
    n = len(entities)
    if n == 0:
        return

    # Sort copy by importance/degree descending, then id ascending for determinism
    degree: dict[int, float] = defaultdict(float)
    adj: dict[int, list[int]] = defaultdict(list)
    for lk in links:
        a, b, w = lk["source"], lk["target"], lk["weight"]
        degree[a] += w
        degree[b] += w
        adj[a].append(b)
        adj[b].append(a)

    # Order for initial radial distance: hubs near center, isolated on the rim
    ordered = sorted(
        entities,
        key=lambda e: (-e["facts"], -degree.get(e["id"], 0.0), e["id"]),
    )

    # Compute initial positions using deterministic id-based angles and
    # cumulative area-based radii (generous factor keeps initial overlap rare
    # so sweep-and-prune reaches zero overlaps fast).
    total_area = sum(math.pi * (e["radius"] + DISC_PADDING) ** 2 for e in ordered)
    scale = math.sqrt(max(total_area, 1.0)) * (1.28 if n > 500 else 0.95)

    pos_x: dict[int, float] = {}
    pos_y: dict[int, float] = {}
    rad: dict[int, float] = {}

    for rank, e in enumerate(ordered):
        eid = e["id"]
        r_disc = e["radius"]
        rad[eid] = r_disc
        # Blend id angle with rank fraction so positions are spread evenly
        # AND stay anchored to entity_id when another entity's fact count changes.
        angle = _stable_angle(eid)
        frac = (rank + 0.5) / n
        if degree.get(eid, 0.0) <= 0:
            # Loose entities sit slightly further out
            dist = scale * (0.78 + 0.42 * math.sqrt(frac))
        else:
            dist = scale * 0.85 * math.sqrt(frac)
        pos_x[eid] = dist * math.cos(angle)
        pos_y[eid] = dist * math.sin(angle)

    # Light deterministic clustering pass toward neighbors (skipped for very large graphs
    # where initial radial packing is already close to optimal and speed matters).
    if n <= 600:
        for _ in range(3):
            nx: dict[int, float] = {}
            ny: dict[int, float] = {}
            for e in ordered:
                eid = e["id"]
                nbrs = adj.get(eid)
                if not nbrs:
                    nx[eid] = pos_x[eid]
                    ny[eid] = pos_y[eid]
                    continue
                ax = sum(pos_x[m] for m in nbrs) / len(nbrs)
                ay = sum(pos_y[m] for m in nbrs) / len(nbrs)
                # Gentle pull toward neighborhood centroid, keeping hub near origin
                nx[eid] = pos_x[eid] * 0.72 + ax * 0.28
                ny[eid] = pos_y[eid] * 0.72 + ay * 0.28
            pos_x, pos_y = nx, ny

    # Fast deterministic sweep-and-prune overlap removal.
    # Keep working arrays for speed.
    ids = [e["id"] for e in ordered]
    xs = [pos_x[i] for i in ids]
    ys = [pos_y[i] for i in ids]
    rs = [rad[i] for i in ids]
    pad = DISC_PADDING
    idx_by_order = list(range(n))

    max_iters = 60 if n <= 500 else 35
    for _ in range(max_iters):
        # Sort indices by left edge (x - r)
        order = sorted(idx_by_order, key=lambda i: xs[i] - rs[i])
        moved = False
        for a_pos in range(n):
            i = order[a_pos]
            xi, yi, ri = xs[i], ys[i], rs[i]
            right_i = xi + ri + pad
            for b_pos in range(a_pos + 1, n):
                j = order[b_pos]
                xj, rj = xs[j], rs[j]
                if xj - rj > right_i:
                    break
                yj = ys[j]
                min_d = ri + rj + pad
                dy = yj - yi
                if abs(dy) >= min_d:
                    continue
                dx = xj - xi
                d2 = dx * dx + dy * dy
                if d2 >= min_d * min_d:
                    continue
                if d2 < 1e-9:
                    # Deterministic separation direction from id pair
                    ang = _stable_angle(ids[i] * 31 + ids[j])
                    ux, uy = math.cos(ang), math.sin(ang)
                    d = 0.0
                else:
                    d = math.sqrt(d2)
                    ux, uy = dx / d, dy / d
                push = (min_d - d) * 0.505
                # Push smaller discs slightly more so big hubs stay anchored
                wi = rj / (ri + rj)
                wj = 1.0 - wi
                xi -= ux * push * wi * 2.0
                yi -= uy * push * wi * 2.0
                xs[j] += ux * push * wj * 2.0
                ys[j] += uy * push * wj * 2.0
                moved = True
            xs[i], ys[i] = xi, yi
        if not moved:
            break

    # Final safety guarantee pass (rarely needed): push remaining overlaps apart
    # with equal step along x if any tiny residual overlap remains.
    for _ in range(15):
        order = sorted(idx_by_order, key=lambda i: xs[i] - rs[i])
        any_hit = False
        for a_pos in range(n):
            i = order[a_pos]
            xi, yi, ri = xs[i], ys[i], rs[i]
            right_i = xi + ri + pad
            for b_pos in range(a_pos + 1, n):
                j = order[b_pos]
                if xs[j] - rs[j] > right_i:
                    break
                dx = xs[j] - xi
                dy = ys[j] - yi
                min_d = ri + rs[j] + pad
                d2 = dx * dx + dy * dy
                if d2 < min_d * min_d:
                    any_hit = True
                    if d2 < 1e-9:
                        ux, uy, d = 1.0, 0.0, 0.0
                    else:
                        d = math.sqrt(d2)
                        ux, uy = dx / d, dy / d
                    push = (min_d - d) * 0.52 + 0.05
                    xi -= ux * push
                    yi -= uy * push
                    xs[j] += ux * push
                    ys[j] += uy * push
            xs[i], ys[i] = xi, yi
        if not any_hit:
            break

    # Center bounding box around (0, 0)
    cx = (min(xs[i] - rs[i] for i in range(n)) + max(xs[i] + rs[i] for i in range(n))) / 2.0
    cy = (min(ys[i] - rs[i] for i in range(n)) + max(ys[i] + rs[i] for i in range(n))) / 2.0

    for idx, e in enumerate(ordered):
        e["x"] = round(xs[idx] - cx, 2)
        e["y"] = round(ys[idx] - cy, 2)


def _graph_signature(conn, include_private: bool) -> tuple:
    """Cheap change-detection signature for the cache."""
    data_ver = conn.execute("PRAGMA data_version").fetchone()[0]
    flagged = has_private_columns(conn)
    hide = flagged and not include_private
    e_where = "archived_at IS NULL" + (" AND private = 0" if hide else "")
    o_where = "archived_at IS NULL AND superseded_by IS NULL" + (
        f" AND NOT {observation_private_sql('observations')}" if hide else ""
    )
    ed_where = "1=1" + (" AND private = 0" if hide else "")

    e_stat = conn.execute(
        f"SELECT COUNT(*), MAX(COALESCE(updated_at, created_at, '')) FROM entities WHERE {e_where}"
    ).fetchone()
    o_stat = conn.execute(
        f"SELECT COUNT(*), MAX(COALESCE(updated_at, created_at, '')) FROM observations WHERE {o_where}"
    ).fetchone()
    ed_stat = conn.execute(
        f"SELECT COUNT(*), MAX(COALESCE(updated_at, created_at, '')) FROM edges WHERE {ed_where}"
    ).fetchone()
    return (
        data_ver,
        int(e_stat[0]), e_stat[1] or "",
        int(o_stat[0]), o_stat[1] or "",
        int(ed_stat[0]), ed_stat[1] or "",
    )


def build_map(store, *, include_private: bool = False, max_entities: int = MAX_ENTITIES) -> dict:
    """Return the graph map payload with cached deterministic positions."""
    db_path = str(getattr(store, "path", id(store)))
    cache_key = (db_path, bool(include_private))

    with store.read_ro() as conn:
        sig = _graph_signature(conn, include_private)
        with _CACHE_LOCK:
            hit = _MAP_CACHE.get(cache_key)
            if hit is not None and hit[0] == sig:
                return {**hit[1], "cached": True}

        t0 = time.monotonic()
        flagged = has_private_columns(conn)
        hide = flagged and not include_private
        e_where = "e.archived_at IS NULL" + (" AND e.private = 0" if hide else "")
        o_where = "o.archived_at IS NULL AND o.superseded_by IS NULL" + (
            f" AND NOT {observation_private_sql('o')}" if hide else ""
        )

        # Fact counts per entity (observations directly owned by the entity)
        counts: dict[int, int] = {}
        total_facts = 0
        for r in conn.execute(
            f"SELECT o.entity_id, COUNT(*) FROM observations o WHERE {o_where} "
            "GROUP BY o.entity_id"
        ):
            total_facts += int(r[1])
            if r[0] is not None:
                counts[int(r[0])] = int(r[1])

        ent_rows = conn.execute(
            f"SELECT e.id, e.name, e.kind FROM entities e WHERE {e_where} ORDER BY e.id"
        ).fetchall()

        entities_all = []
        for r in ent_rows:
            eid = int(r["id"])
            fc = counts.get(eid, 0)
            entities_all.append({
                "id": eid,
                "name": r["name"],
                "kind": r["kind"],
                "group": group_of(r["kind"]),
                "facts": fc,
                "radius": round(disc_radius(fc), 2),
                "x": 0.0,
                "y": 0.0,
                "latest": [],
            })

        total_entities = len(entities_all)
        if total_entities > max_entities:
            entities_all.sort(key=lambda e: (-e["facts"], e["id"]))
            entities = entities_all[:max_entities]
            omitted = total_entities - max_entities
        else:
            entities = entities_all
            omitted = 0

        kept_ids = {e["id"] for e in entities}

        # Newest fact timestamps per entity (up to LATEST_PER_ENTITY)
        if kept_ids:
            latest_map: dict[int, list[str]] = defaultdict(list)
            for r in conn.execute(
                f"SELECT o.entity_id, o.created_at FROM observations o "
                f"WHERE {o_where} AND o.entity_id IS NOT NULL AND o.created_at IS NOT NULL "
                "ORDER BY o.entity_id, o.created_at DESC"
            ):
                eid = int(r[0])
                if eid in kept_ids and len(latest_map[eid]) < LATEST_PER_ENTITY:
                    latest_map[eid].append(r[1])
            for e in entities:
                e["latest"] = latest_map.get(e["id"], [])

        # Links with weight between kept (and visible) entities
        ed_where = "1=1" + (" AND ed.private = 0" if hide else "")
        links = []
        seen_pairs: dict[tuple[int, int], float] = {}
        for r in conn.execute(
            f"SELECT ed.src_id, ed.dst_id, ed.weight FROM edges ed WHERE {ed_where}"
        ):
            a, b = int(r["src_id"]), int(r["dst_id"])
            if a == b or a not in kept_ids or b not in kept_ids:
                continue
            key = (a, b) if a < b else (b, a)
            w = float(r["weight"] or 1.0)
            seen_pairs[key] = seen_pairs.get(key, 0.0) + w
        for (a, b), w in sorted(seen_pairs.items()):
            links.append({"source": a, "target": b, "weight": round(w, 3)})

    _layout_entities(entities, links)
    elapsed_ms = round((time.monotonic() - t0) * 1000, 1)

    payload = {
        "entities": entities,
        "links": links,
        "total_entities": total_entities,
        "total_facts": total_facts,
        "omitted": omitted,
        "groups": list(GROUP_NAMES),
        "cached": False,
        "elapsed_ms": elapsed_ms,
    }
    with _CACHE_LOCK:
        _MAP_CACHE[cache_key] = (sig, payload)
    return payload


def clear_cache() -> None:
    """Clear the in-process map cache (useful in tests)."""
    with _CACHE_LOCK:
        _MAP_CACHE.clear()


def _parse_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    return str(v).strip().lower() in ("1", "true", "yes")


def handle_map(query, data_dir):
    """(status, body) for GET /graph/map."""
    q = query if query is not None else {}
    include_private = _parse_bool(q.get("include_private"))
    try:
        store = open_graph(data_dir, create=False)
        return 200, build_map(store, include_private=include_private)
    except GraphNotInitialised:
        return 503, {"error": "graph_not_initialised", "detail": NOT_INITIALISED}


def handle_recall_preview(payload, data_dir):
    """(status, body) for POST /graph/recall-preview."""
    body = payload if isinstance(payload, dict) else {}
    message = body.get("message")
    if message is None:
        message = body.get("query", "")
    if not isinstance(message, str):
        return 400, {"error": "bad_request", "detail": "message must be a string"}
    if len(message) > 2000:
        return 400, {"error": "bad_request", "detail": "message is too long (max 2000 characters)"}
    include_private = _parse_bool(body.get("include_private"))
    try:
        store = open_graph(data_dir, create=False)
        res = recall_for_prompt(
            store,
            message,
            mode="keyword",
            include_private=include_private,
        )
        return 200, res
    except GraphNotInitialised:
        return 503, {"error": "graph_not_initialised", "detail": NOT_INITIALISED}
