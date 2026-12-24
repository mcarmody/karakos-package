#!/usr/bin/env python3
"""Graph hygiene: type collisions, sentence-fragment names, orphans.

Karakos review 2026-09-23, Track A item #30 (data half — write-side guards
shipped in PR #242). Evidence: reports/2026-09-23-karakos-review/
3-memory-skills-docs.md, finding A13.

Three independent passes over the knowledge graph:

1. **Same-name type collisions.** 114 names in the live graph exist as more
   than one type in the same namespace ("amos" as both Agent and Person,
   "my-app" as a Person). For each group, the type with the most supporting
   evidence (active edges + active observations) is treated as correct and
   the other type(s) are merged into it — properties deep-merged, edges
   repointed, observations reattached, the entity_embeddings row carried
   over if the survivor lacks one, loser tombstoned `status='merged'`.
   A Person-typed variant may only survive the merge when it carries
   person-shaped signal — contact properties (email/phone/address/birthday/
   handle) or a family/friend/works-with edge to a known Person. Person is
   the write path's silent fallback (`inferred_type = entity_type or
   "Person"`), so a same-name Person row is more often that fallback
   artifact than a real person, and raw activity count alone must not let
   it beat an explicitly-typed competitor. Without signal, Person is
   excluded from the vote entirely and always loses — its edges,
   observations and properties merge into the best non-Person variant,
   ranked by evidence. If the non-Person variants tie (including an
   all-zero tie), or two non-Person types tie even with a signal-bearing
   Person also present but not tied for top, the group is listed under
   REVIEW instead of guessed.

2. **Sentence-fragment names.** 48 entity names in the live graph are
   prose fragments ending in "." ("Autostash to Work Around This.",
   "356 Stubs + 3,534 Edges."). For each: if an entity already exists under
   the cleaned (period-stripped) name, merge the fragment into it. Else,
   only rename to the cleaned name if it carries a positive signal that
   it's actually a label now — not still mid-sentence (no leading pronoun/
   article/preposition, no leading digit). Otherwise list under REVIEW
   rather than guess — stripping the period alone does not turn prose into
   a name ("This Gating Pass." strips to "This Gating Pass", still a
   sentence fragment).

3. **Orphans** (active entities with zero active edges — 54% of the graph).
   Report only, grouped by type. Never deleted or modified — the spec is
   explicit that orphans are a report, not a hygiene action.

Usage:
    bin/graph-hygiene.py case-dedup [--apply] [--cross-namespace] [--db PATH]
        # merge case-variant duplicate entities (was bin/kg-dedup.py)
    bin/graph-hygiene.py                # dry run (default), report only
    bin/graph-hygiene.py --apply        # perform merges/renames (backs up first)
    bin/graph-hygiene.py --db /path/to/copy.db   # point at a specific DB file

Before any --apply, a `sqlite3` `.backup`-API copy of the DB is written next
to it (`<name>.db.bak-<timestamp>`) and its path is printed. Run --dry-run
against a COPY of the live graph, never the live file directly, and never
run --apply against the live DB without a human decision — see
specs/2026-09-24-track-a-remainder-plan.md.
"""

import argparse
import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

DB_FILE = Path.home() / ".local" / "share" / "amos" / "knowledge_graph.db"

AGENT_NAME = "graph-hygiene"

# ─── shared small helpers (mirrors bin/kg-dedup.py's merge idiom) ──────────


def load_props(raw):
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def deep_merge(existing, incoming):
    """Survivor wins on scalar conflict; objects recurse; arrays append-dedup."""
    if existing is None:
        existing = {}
    if incoming is None:
        return existing
    result = dict(existing)
    for key, val in incoming.items():
        if key not in result or result[key] is None:
            result[key] = val
        elif isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], val)
        elif isinstance(val, list) and isinstance(result.get(key), list):
            for item in val:
                if item not in result[key]:
                    result[key].append(item)
        # else: survivor's value stands
    return result


def edge_count(conn, entity_id):
    return conn.execute(
        "SELECT count(*) FROM edges WHERE (source_id = ? OR target_id = ?) AND status = 'active'",
        (entity_id, entity_id),
    ).fetchone()[0]


def has_table(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)
    ).fetchone() is not None


def observation_count(conn, entity_id):
    if not has_table(conn, "observations"):
        return 0  # pre-WESTMARCH schema — nothing to count, not an error
    row = conn.execute(
        "SELECT count(*) FROM observations WHERE entity_id = ? AND status = 'active'",
        (entity_id,),
    ).fetchone()
    return row[0] if row else 0


def repoint_edges(conn, loser_id, survivor_id):
    """Move loser's edges onto the survivor. Returns (moved, dropped)."""
    moved = dropped = 0
    edges = conn.execute(
        "SELECT id, source_id, target_id, relation FROM edges WHERE source_id = ? OR target_id = ?",
        (loser_id, loser_id),
    ).fetchall()

    for e in edges:
        new_source = survivor_id if e["source_id"] == loser_id else e["source_id"]
        new_target = survivor_id if e["target_id"] == loser_id else e["target_id"]

        if new_source == new_target:
            conn.execute("DELETE FROM edges WHERE id = ?", (e["id"],))
            dropped += 1
            continue

        clash = conn.execute(
            "SELECT id FROM edges WHERE source_id = ? AND target_id = ? AND relation = ? AND id != ?",
            (new_source, new_target, e["relation"], e["id"]),
        ).fetchone()
        if clash:
            conn.execute("DELETE FROM edges WHERE id = ?", (e["id"],))
            dropped += 1
            continue

        conn.execute(
            "UPDATE edges SET source_id = ?, target_id = ?, updated_at = ? WHERE id = ?",
            (new_source, new_target, datetime.now().isoformat(), e["id"]),
        )
        moved += 1
    return moved, dropped


def move_observations(conn, loser, survivor):
    """Reattach loser's observations (and observation_links) onto the survivor."""
    if not has_table(conn, "observations"):
        return 0
    now = datetime.now().isoformat()
    obs_rows = conn.execute(
        "SELECT id FROM observations WHERE entity_id = ?", (loser["id"],)
    ).fetchall()
    for row in obs_rows:
        conn.execute(
            "UPDATE observations SET entity_id = ?, entity_type = ?, entity_name = ?, "
            "entity_namespace = ?, updated_at = ? WHERE id = ?",
            (survivor["id"], survivor["type"], survivor["name"], survivor["namespace"],
             now, row["id"]),
        )
    moved = len(obs_rows)

    if has_table(conn, "observation_links"):
        link_rows = conn.execute(
            "SELECT observation_id, entity_type, entity_name, entity_namespace "
            "FROM observation_links WHERE entity_id = ?", (loser["id"],)
        ).fetchall()
        for link in link_rows:
            clash = conn.execute(
                "SELECT 1 FROM observation_links WHERE observation_id = ? AND entity_type = ? "
                "AND entity_name = ? AND entity_namespace = ?",
                (link["observation_id"], survivor["type"], survivor["name"], survivor["namespace"]),
            ).fetchone()
            if clash:
                conn.execute(
                    "DELETE FROM observation_links WHERE observation_id = ? AND entity_type = ? "
                    "AND entity_name = ? AND entity_namespace = ?",
                    (link["observation_id"], link["entity_type"], link["entity_name"], link["entity_namespace"]),
                )
            else:
                conn.execute(
                    "UPDATE observation_links SET entity_id = ?, entity_type = ?, entity_name = ?, "
                    "entity_namespace = ? WHERE observation_id = ? AND entity_type = ? AND entity_name = ? "
                    "AND entity_namespace = ?",
                    (survivor["id"], survivor["type"], survivor["name"], survivor["namespace"],
                     link["observation_id"], link["entity_type"], link["entity_name"], link["entity_namespace"]),
                )
    return moved


def move_embedding(conn, loser, survivor):
    """Carry the loser's entity_embeddings row onto the survivor if it has none.

    Otherwise drop the loser's row — properties just changed under the
    survivor, so its existing embedding (if any) is already stale and gets
    recomputed by the normal backfill path (graph_vectors.py), not here.
    """
    if not has_table(conn, "entity_embeddings"):
        return None
    loser_emb = conn.execute(
        "SELECT text_hash, model, embedding FROM entity_embeddings WHERE entity_id = ?",
        (loser["id"],),
    ).fetchone()
    if loser_emb is None:
        return None
    survivor_emb = conn.execute(
        "SELECT 1 FROM entity_embeddings WHERE entity_id = ?", (survivor["id"],)
    ).fetchone()
    now = datetime.now().isoformat()
    if survivor_emb is None:
        conn.execute(
            "INSERT INTO entity_embeddings (entity_id, text_hash, model, embedding, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (survivor["id"], loser_emb["text_hash"], loser_emb["model"], loser_emb["embedding"], now),
        )
        conn.execute("DELETE FROM entity_embeddings WHERE entity_id = ?", (loser["id"],))
        return "carried"
    conn.execute("DELETE FROM entity_embeddings WHERE entity_id = ?", (loser["id"],))
    return "dropped_stale"


def log_audit(conn, action, entity_type, entity_name, details):
    conn.execute(
        "INSERT INTO audit_log (agent, action, entity_type, entity_name, details) VALUES (?, ?, ?, ?, ?)",
        (AGENT_NAME, action, entity_type, entity_name, json.dumps(details)),
    )


def merge_entity_into(conn, loser, survivor, action, apply_changes):
    """Merge `loser` entity row into `survivor` entity row.

    Returns a report dict. When apply_changes is False, no writes happen —
    the report describes what WOULD happen.
    """
    report = {
        "action": action,
        "survivor_id": survivor["id"],
        "survivor_type": survivor["type"],
        "survivor_name": survivor["name"],
        "loser_id": loser["id"],
        "loser_type": loser["type"],
        "loser_name": loser["name"],
        "namespace": survivor["namespace"],
        "edges_moved": 0,
        "edges_dropped": 0,
        "observations_moved": 0,
        "embedding": None,
    }
    if not apply_changes:
        report["edges_moved"] = edge_count(conn, loser["id"])
        report["observations_moved"] = observation_count(conn, loser["id"])
        return report

    now = datetime.now().isoformat()

    survivor_props = load_props(survivor["properties"])
    loser_props = load_props(loser["properties"])
    aka = set(survivor_props.get("aka") or [])
    if loser["name"] != survivor["name"]:
        aka.add(loser["name"])
    if loser["type"] != survivor["type"]:
        aka_types = set(survivor_props.get("merged_types") or [])
        aka_types.add(loser["type"])
        survivor_props["merged_types"] = sorted(aka_types)
    merged_props = deep_merge(survivor_props, loser_props)
    if aka:
        merged_props["aka"] = sorted(aka)

    moved, dropped = repoint_edges(conn, loser["id"], survivor["id"])
    report["edges_moved"] = moved
    report["edges_dropped"] = dropped
    report["observations_moved"] = move_observations(conn, loser, survivor)
    report["embedding"] = move_embedding(conn, loser, survivor)

    # Tombstone the loser BEFORE touching the survivor's row — a rename
    # collision on UNIQUE(type, name, namespace) is otherwise possible when
    # the loser and survivor share a name (the fragment-merge case).
    loser_props_out = load_props(loser["properties"])
    loser_props_out["merged_into"] = survivor["id"]
    conn.execute(
        "UPDATE entities SET status = 'merged', properties = ?, name = ?, updated_at = ? WHERE id = ?",
        (json.dumps(loser_props_out),
         f"{loser['name']} [merged#{survivor['id']}]", now, loser["id"]),
    )

    conn.execute(
        "UPDATE entities SET properties = ?, updated_at = ? WHERE id = ?",
        (json.dumps(merged_props) if merged_props else None, now, survivor["id"]),
    )

    log_audit(conn, action, survivor["type"], survivor["name"], report)
    return report


# ─── Pass 1: same-name type collisions ──────────────────────────────────────


def find_type_collisions(conn):
    rows = conn.execute(
        """SELECT id, type, name, namespace, properties, created_at
           FROM entities WHERE status = 'active'
           ORDER BY namespace, lower(name), type, id"""
    ).fetchall()
    groups = {}
    for r in rows:
        key = (r["namespace"], r["name"].lower())
        groups.setdefault(key, []).append(r)
    # A collision needs more than one distinct TYPE in the group.
    return [g for g in groups.values() if len({r["type"] for r in g}) > 1]


_PERSON_SIGNAL_PROPS = ("phone", "email", "address", "birthday", "handle")
_PERSON_SIGNAL_RELATIONS = {"married_to", "parent_of", "child_of", "friends_with",
                            "lives_at", "studied_at"}


def _person_has_signal(conn, row):
    """True if a Person-typed row carries evidence that it is actually a person
    (contact properties, or a family/friend relation) rather than the
    write path's silent Person fallback landing on a non-person entity."""
    props = load_props(row["properties"])
    if any(props.get(k) for k in _PERSON_SIGNAL_PROPS):
        return True
    rows = conn.execute(
        "SELECT relation FROM edges WHERE (source_id = ? OR target_id = ?) AND status = 'active'",
        (row["id"], row["id"]),
    ).fetchall()
    return any(rr["relation"] in _PERSON_SIGNAL_RELATIONS for rr in rows)


def decide_type_winner(conn, group):
    """Pick the entity whose type has the most supporting evidence.

    A Person-typed variant is only eligible to win when it carries
    person-shaped signal (see _person_has_signal) — contact properties or a
    family/friend/works-with edge to a known Person. Without that signal it
    is dropped from the vote entirely: it always loses, regardless of how
    much raw edge/observation evidence sits on its row.

    Root cause (finding A13): `inferred_type = entity_type or "Person"`
    makes Person the write path's silent fallback when no type was given,
    so a same-name Person row is more likely to BE that fallback artifact
    than the truth. A live dry run found collision groups where an unsigned
    Person row won anyway against a Service, Agent or Project row
    of the same name. A half-weight discount on
    Person's evidence was not enough to stop that, since Person can still
    out-accumulate a competitor even at half credit. Exclusion is
    categorical: among the remaining (non-Person, or signal-bearing Person)
    candidates, evidence = active edges + active observations decides the
    winner. Evidence is not otherwise adjusted. Returns
    (winner_row_or_None, reason_if_ambiguous_or_None).
    """
    def score(r):
        return float(edge_count(conn, r["id"]) + observation_count(conn, r["id"]))

    candidates = [
        r for r in group
        if r["type"] != "Person" or _person_has_signal(conn, r)
    ]
    if not candidates:
        # Every variant in the group is an unsigned Person — shouldn't
        # happen (a collision group has >1 distinct type by construction),
        # but don't guess if it somehow does.
        return None, "no eligible variant — every Person row lacks person-shaped signal"

    scored = [(r, score(r)) for r in candidates]
    top_score = max(s for _, s in scored)
    tied = [r for r, s in scored if s == top_score]

    if len(tied) == 1:
        return tied[0], None

    # Tie among the top-scoring candidates: prefer a signal-bearing Person
    # if exactly one is among them — confirmed person-shaped evidence beats
    # an ambiguous guess between unrelated non-Person types. Otherwise
    # (a tie among non-Person types, with or without a Person elsewhere in
    # the group) don't guess.
    person_tied = [r for r in tied if r["type"] == "Person"]
    if len(person_tied) == 1:
        return person_tied[0], None

    types = ", ".join(sorted({r["type"] for r in tied}))
    return None, f"tied evidence ({top_score:g}) across types: {types}"


def process_type_collisions(conn, apply_changes):
    groups = find_type_collisions(conn)
    merges = []
    review = []
    for group in groups:
        winner, reason = decide_type_winner(conn, group)
        if winner is None:
            review.append({
                "namespace": group[0]["namespace"],
                "name": group[0]["name"],
                "types": sorted({r["type"] for r in group}),
                "reason": reason,
            })
            continue
        for loser in group:
            if loser["id"] == winner["id"]:
                continue
            rep = merge_entity_into(conn, loser, winner, "merge_type_collision", apply_changes)
            merges.append(rep)
    return merges, review


# ─── Pass 2: sentence-fragment names ────────────────────────────────────────

_FRAGMENT_MAX_WORDS = 6
_FRAGMENT_MAX_LEN = 80

# Stripping the trailing period alone does not turn prose into a label —
# "This Gating Pass." strips to "This Gating Pass", which still reads as a
# sentence continuation, not a name. Renaming is gated on a positive signal:
# the cleaned name must not itself look like it is still mid-sentence
# (leading pronoun/article/preposition, or leading digit — "356 Stubs +
# 3,534 Edges" is leftover console output, not a label). Anything that
# fails this goes to REVIEW instead of being renamed on a guess.
_FRAGMENT_BAD_LEADING_WORDS = {
    "this", "that", "it", "its", "these", "those", "there",
    "a", "an", "the", "and", "but", "or", "if", "then",
    "to", "of", "in", "on", "at", "by", "for", "with", "from",
}


def is_fragment_name(name):
    """True if `name` looks like a sentence fragment rather than a label.

    Heuristic matches the review's own evidence: multi-word names ending in
    a single trailing period, with no other sentence-ending punctuation
    inside — "Autostash to Work Around This.", "356 Stubs + 3,534 Edges.".
    A single trailing-period token ("Ph.D." or a genuine abbreviation) is
    deliberately out of scope: it doesn't have a second word before the dot.
    """
    n = (name or "").strip()
    if not n.endswith("."):
        return False
    body = n[:-1].strip()
    if not body or "." in body:
        return False
    return len(body.split()) > 1


def find_fragment_entities(conn):
    rows = conn.execute(
        "SELECT id, type, name, namespace, properties, created_at FROM entities WHERE status = 'active'"
    ).fetchall()
    return [r for r in rows if is_fragment_name(r["name"])]


def find_entity_exact(conn, entity_type, namespace, name, exclude_id):
    return conn.execute(
        "SELECT * FROM entities WHERE type = ? AND namespace = ? AND lower(name) = lower(?) "
        "AND status = 'active' AND id != ?",
        (entity_type, namespace, name, exclude_id),
    ).fetchone()


def clean_fragment_name(name):
    body = name.strip()[:-1].strip()
    return " ".join(body.split())


def resolve_fragment(row, existing_clean_match):
    """Decide what to do with one fragment-named entity.

    Returns a dict describing the decision: action is 'merge', 'rename', or
    'skip' (skip means: unclear, listed for review, nothing touched).
    """
    cleaned = clean_fragment_name(row["name"])
    if existing_clean_match is not None:
        return {"action": "merge", "cleaned": cleaned, "target": existing_clean_match}
    words = cleaned.split()
    first_ok = bool(words) and words[0].lower() not in _FRAGMENT_BAD_LEADING_WORDS \
        and not words[0][0].isdigit()
    looks_like_label = (
        len(cleaned) <= _FRAGMENT_MAX_LEN
        and 1 <= len(words) <= _FRAGMENT_MAX_WORDS
        and not re.search(r"[.!?]", cleaned)
        and first_ok
    )
    if looks_like_label:
        return {"action": "rename", "cleaned": cleaned}
    return {"action": "skip", "cleaned": cleaned,
            "reason": "cleaned name still reads like a sentence fragment, not a label "
                      "(leading pronoun/article/preposition/digit, or too long)"}


def process_fragments(conn, apply_changes):
    renames = []
    merges = []
    review = []
    for row in find_fragment_entities(conn):
        existing = find_entity_exact(conn, row["type"], row["namespace"],
                                      clean_fragment_name(row["name"]), row["id"])
        decision = resolve_fragment(row, existing)
        if decision["action"] == "merge":
            rep = merge_entity_into(conn, row, decision["target"], "merge_fragment_name", apply_changes)
            rep["fragment_name"] = row["name"]
            merges.append(rep)
        elif decision["action"] == "rename":
            report = {
                "id": row["id"], "type": row["type"], "namespace": row["namespace"],
                "was": row["name"], "renamed_to": decision["cleaned"],
            }
            if apply_changes:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE entities SET name = ?, updated_at = ? WHERE id = ?",
                    (decision["cleaned"], now, row["id"]),
                )
                log_audit(conn, "rename_fragment_name", row["type"], decision["cleaned"], report)
            renames.append(report)
        else:
            review.append({
                "id": row["id"], "type": row["type"], "namespace": row["namespace"],
                "name": row["name"], "reason": decision["reason"],
            })
    return renames, merges, review


# ─── Pass 3: orphans (report only) ──────────────────────────────────────────


def find_orphans(conn):
    rows = conn.execute(
        "SELECT id, type, name, namespace FROM entities WHERE status = 'active'"
    ).fetchall()
    orphans = [r for r in rows if edge_count(conn, r["id"]) == 0]
    grouped = {}
    for r in orphans:
        grouped.setdefault(r["type"], []).append(r["name"])
    return grouped, len(rows)


# ─── backup ──────────────────────────────────────────────────────────────


def backup_db(db_path):
    """Timestamped backup via sqlite3's own backup API (safe under WAL,
    unlike a raw file copy while the DB may be open elsewhere)."""
    backup_path = db_path.with_name(f"{db_path.stem}.db.bak-{datetime.now():%Y%m%d-%H%M%S}")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(backup_path))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    return backup_path


# ─── report printing ─────────────────────────────────────────────────────


def print_report(label, apply_changes, collision_merges, collision_review,
                  fragment_renames, fragment_merges, fragment_review,
                  orphans_by_type, total_active):
    mode = "APPLYING" if apply_changes else "DRY RUN"
    print(f"{mode} — {label}\n")

    print(f"=== Type collisions: {len(collision_merges)} merge(s), "
          f"{len(collision_review)} ambiguous ===")
    for rep in collision_merges:
        print(f"  merge ({rep['loser_type']}, {rep['loser_name']!r}) into "
              f"({rep['survivor_type']}, {rep['survivor_name']!r}) "
              f"[{rep['namespace']}] — {rep['edges_moved']} edges, "
              f"{rep['observations_moved']} observations")
    for item in collision_review:
        print(f"  REVIEW [{item['namespace']}] {item['name']!r}: "
              f"types {item['types']} — {item['reason']}")
    print()

    print(f"=== Fragment names: {len(fragment_renames)} rename(s), "
          f"{len(fragment_merges)} merge(s), {len(fragment_review)} unclear ===")
    for rep in fragment_renames:
        print(f"  rename ({rep['type']}) {rep['was']!r} -> {rep['renamed_to']!r}")
    for rep in fragment_merges:
        print(f"  merge fragment {rep['fragment_name']!r} into "
              f"({rep['survivor_type']}, {rep['survivor_name']!r})")
    for item in fragment_review:
        print(f"  REVIEW [{item['namespace']}] ({item['type']}) {item['name']!r}: {item['reason']}")
    print()

    total_orphans = sum(len(v) for v in orphans_by_type.values())
    pct = (100.0 * total_orphans / total_active) if total_active else 0.0
    print(f"=== Orphans (report only, never modified): {total_orphans}/{total_active} "
          f"active entities ({pct:.0f}%) ===")
    for etype in sorted(orphans_by_type):
        names = orphans_by_type[etype]
        print(f"  {etype}: {len(names)}")
    print()


# ─── `case-dedup` mode (formerly bin/kg-dedup.py; ANDURIL consolidation 2026-09-30) ──
# Merges case-variant duplicate entities (a different pass from the three
# above: it keys on lower(name), type[, namespace], not on type collisions or
# fragments). bin/kg-dedup.py remains as a shim that forwards here. It reuses
# this module's load_props / deep_merge / edge_count / repoint_edges, which
# were byte-for-byte the same code in both files.

_CASE_DEDUP_DOC = """Merge case-variant duplicate entities in the knowledge graph.

The `entities` table has `UNIQUE(type, name, namespace)` — a CASE-SENSITIVE
constraint. `_normalize_entity_name()` is not deterministic across input
casings ("MY-APP" is preserved as an all-caps token, "my-app" title-cases to
"My-App", "My-app" capitalize()s to "My-app"), so the same entity written
three different ways lands in three different rows. Once that happens, the
`memory write` ambiguity check sees multiple matches and hard-fails every
subsequent write to that entity.

This merges each (lower(name), type, namespace) group down to one row:

  survivor      most edges, then most property keys, then lowest id  (keep data)
  canonical name  the OLDEST row's name                              (keep intent)

Those are separate decisions on purpose. The oldest spelling is the one written
deliberately when the entity was first established; later variants are drive-by
normalization artifacts. The survivor is whichever row actually accumulated the
graph. Merged-away spellings are preserved in `properties.aka` so nothing is
lost, and every merge is written to `audit_log`.

Losers are tombstoned `status='merged'` with `properties.merged_into`, not
deleted — the graph is recoverable.

Usage:
    bin/graph-hygiene.py case-dedup                # dry run, report only
    bin/graph-hygiene.py case-dedup --apply        # perform the merge (backs up the DB first)
    bin/graph-hygiene.py case-dedup --apply --cross-namespace   # also merge across namespaces
"""


def find_case_groups(conn, cross_namespace=False):
    """Return duplicate groups as lists of entity rows."""
    key_sql = "lower(name), type" if cross_namespace else "lower(name), type, namespace"
    rows = conn.execute(
        f"""SELECT id, type, name, namespace, properties, created_at
            FROM entities
            WHERE status = 'active'
            ORDER BY {key_sql}, created_at, id"""
    ).fetchall()

    groups = {}
    for r in rows:
        key = (r["name"].lower(), r["type"])
        if not cross_namespace:
            key = key + (r["namespace"],)
        groups.setdefault(key, []).append(r)
    return [g for g in groups.values() if len(g) > 1]


def case_pick_survivor(conn, group):
    """Most edges, then most property keys, then lowest id."""
    def score(r):
        return (edge_count(conn, r["id"]), len(load_props(r["properties"])), -r["id"])
    return max(group, key=score)


def case_pick_canonical_name(group):
    """Oldest row's spelling — created_at, then id as tiebreak."""
    return min(group, key=lambda r: (r["created_at"] or "", r["id"]))["name"]


def merge_case_group(conn, group, apply_changes):
    survivor = case_pick_survivor(conn, group)
    canonical = case_pick_canonical_name(group)
    losers = [r for r in group if r["id"] != survivor["id"]]

    props = load_props(survivor["properties"])
    aka = set(props.get("aka") or [])
    moved = dropped = 0

    for loser in losers:
        moved_l, dropped_l = (repoint_edges(conn, loser["id"], survivor["id"])
                              if apply_changes else (0, 0))
        moved += moved_l
        dropped += dropped_l
        props = deep_merge(props, load_props(loser["properties"]))
        if loser["name"] != canonical:
            aka.add(loser["name"])

    if survivor["name"] != canonical:
        aka.add(survivor["name"])
    aka.discard(canonical)
    if aka:
        props["aka"] = sorted(aka)

    report = {
        "key": f"{survivor['type']}/{survivor['namespace']}/{canonical}",
        "survivor_id": survivor["id"],
        "canonical": canonical,
        "was": survivor["name"],
        "losers": [(r["id"], r["name"]) for r in losers],
        "edges_moved": moved,
        "edges_dropped": dropped,
    }

    if not apply_changes:
        return report

    now = datetime.now().isoformat()

    # Tombstone the losers BEFORE renaming the survivor. The canonical name is
    # usually still held by a loser row, and UNIQUE(type, name, namespace) is
    # enforced immediately — renaming the survivor first collides every time.
    for loser in losers:
        loser_props = load_props(loser["properties"])
        loser_props["merged_into"] = survivor["id"]
        # Rename the tombstone so it can never re-collide on UNIQUE(type,name,ns)
        # if the same spelling is written again.
        conn.execute(
            "UPDATE entities SET status = 'merged', properties = ?, name = ?, updated_at = ? WHERE id = ?",
            (json.dumps(loser_props), f"{loser['name']} [merged#{survivor['id']}]", now, loser["id"]),
        )

    conn.execute(
        "UPDATE entities SET name = ?, properties = ?, updated_at = ? WHERE id = ?",
        (canonical, json.dumps(props) if props else None, now, survivor["id"]),
    )

    conn.execute(
        "INSERT INTO audit_log (agent, action, entity_type, entity_name, details) VALUES (?, ?, ?, ?, ?)",
        ("amos", "merge_entities", survivor["type"], canonical, json.dumps(report)),
    )
    return report


def case_dedup_main(argv=None):
    ap = argparse.ArgumentParser(prog="graph-hygiene.py case-dedup", description=_CASE_DEDUP_DOC,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="perform the merge (default: dry run)")
    ap.add_argument("--cross-namespace", action="store_true",
                    help="also merge duplicates that differ only by namespace")
    ap.add_argument("--db", default=str(DB_FILE))
    args = ap.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"No such DB: {db_path}", file=sys.stderr)
        return 1

    if args.apply:
        backup = db_path.with_suffix(f".db.bak-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(db_path, backup)
        print(f"Backup: {backup}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    groups = find_case_groups(conn, args.cross_namespace)
    if not groups:
        print("No duplicate entities found.")
        return 0

    print(f"{'APPLYING' if args.apply else 'DRY RUN'} — {len(groups)} duplicate groups\n")
    total_losers = total_moved = total_dropped = 0
    for group in groups:
        rep = merge_case_group(conn, group, args.apply)
        losers = ", ".join(f"{i}:{n}" for i, n in rep["losers"])
        rename = "" if rep["was"] == rep["canonical"] else f"  (renamed from {rep['was']!r})"
        print(f"  {rep['key']}{rename}")
        print(f"    keep {rep['survivor_id']} as {rep['canonical']!r}; merge {losers}")
        if rep["edges_moved"] or rep["edges_dropped"]:
            print(f"    edges: {rep['edges_moved']} moved, {rep['edges_dropped']} redundant")
        total_losers += len(rep["losers"])
        total_moved += rep["edges_moved"]
        total_dropped += rep["edges_dropped"]

    if args.apply:
        conn.commit()
        print(f"\nMerged {total_losers} duplicate rows into {len(groups)} entities "
              f"({total_moved} edges repointed, {total_dropped} redundant edges removed).")
    else:
        conn.rollback()
        print(f"\n{total_losers} rows would be merged into {len(groups)} entities. "
              f"Re-run with --apply.")

    conn.close()
    return 0




def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "case-dedup":
        return case_dedup_main(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="perform merges/renames (default: dry run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit dry run (default behavior)")
    ap.add_argument("--db", default=str(DB_FILE))
    ap.add_argument("--json", action="store_true", help="also emit a machine-readable JSON summary")
    args = ap.parse_args(argv)

    apply_changes = bool(args.apply) and not args.dry_run

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"No such DB: {db_path}", file=sys.stderr)
        return 1

    if apply_changes:
        backup_path = backup_db(db_path)
        print(f"Backup: {backup_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    collision_merges, collision_review = process_type_collisions(conn, apply_changes)
    fragment_renames, fragment_merges, fragment_review = process_fragments(conn, apply_changes)
    orphans_by_type, total_active = find_orphans(conn)

    if apply_changes:
        conn.commit()
    else:
        conn.rollback()

    print_report(str(db_path), apply_changes, collision_merges, collision_review,
                 fragment_renames, fragment_merges, fragment_review,
                 orphans_by_type, total_active)

    if apply_changes:
        # Merges and renames are raw SQL and bypass the NOSTOS op log, so
        # memsync shards never receive them. Found 2026-09-24: after the
        # first live --apply on the Pi, the desktop still served the old
        # Person/Project rows until it was re-bootstrapped.
        print("Applied on this host only. These writes bypass the memsync op log: "
              "on every memsync shard (the desktop included) run "
              "`.venv/bin/python bin/nostos-memsync.py sync && "
              ".venv/bin/python bin/nostos-memsync.py bootstrap --graph shared --force`.")
    else:
        print("Dry run — no changes made. Re-run with --apply to perform them "
              "(against a COPY first; see module docstring).")

    if args.json:
        summary = {
            "mode": "apply" if apply_changes else "dry_run",
            "db": str(db_path),
            "type_collisions": {
                "merges": [dict(r) for r in collision_merges],
                "review": collision_review,
            },
            "fragment_names": {
                "renames": fragment_renames,
                "merges": [dict(r) for r in fragment_merges],
                "review": fragment_review,
            },
            "orphans": {
                "total_active_entities": total_active,
                "by_type_counts": {t: len(v) for t, v in orphans_by_type.items()},
            },
        }
        print(json.dumps(summary, indent=2, default=str))

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
