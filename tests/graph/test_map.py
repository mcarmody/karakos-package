"""Tests for lib/graph/map.py: determinism, overlap, privacy, caching, preview parity, speed."""
import json
import os
import random
import subprocess
import time
from pathlib import Path

import pytest

from lib.graph import map as gm
from lib.graph import recall as R
from lib.graph.store import open_graph

HOOK_SCRIPT = Path(__file__).resolve().parents[2] / "system" / "hooks" / "inject-recall.py"


def _no_overlaps(entities):
    by_x = sorted(entities, key=lambda e: e["x"] - e["radius"])
    for i in range(len(by_x)):
        a = by_x[i]
        ra = a["x"] + a["radius"]
        for j in range(i + 1, len(by_x)):
            b = by_x[j]
            if b["x"] - b["radius"] > ra:
                break
            dist2 = (a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2
            min_d = a["radius"] + b["radius"] - 0.01
            if dist2 < min_d * min_d:
                return (a["id"], b["id"], dist2 ** 0.5, a["radius"] + b["radius"])
    return None


@pytest.fixture
def sample_store(tmp_path):
    gm.clear_cache()
    s = open_graph(tmp_path / "data", create=True)
    s.add_observation("Alice enjoys chamomile tea in the evening", importance=7, entity="Alice",
                      entity_kind="person", embed=False)
    s.add_observation("Alice runs five miles on Tuesdays", importance=6, entity="Alice",
                      entity_kind="person", embed=False)
    s.add_observation("Garden Shed padlock rotates in spring", importance=6, entity="Garden Shed",
                      entity_kind="location", embed=False)
    s.add_observation("Kitchen Remodel uses white oak fronts", importance=8, entity="Kitchen Remodel",
                      entity_kind="project", embed=False)
    s.add_observation("Router portal responds at 198.51.100.1", importance=7, entity="Router",
                      entity_kind="device", embed=False)
    s.add_observation("Mystery gadget needs fresh batteries", importance=5, entity="Gadget",
                      entity_kind="exotic_custom_kind", embed=False)
    s.add_observation("Private surprise gift is in the attic", importance=9, entity="Alice",
                      entity_kind="person", private=True, embed=False)
    s.add_observation("Secret entity note", importance=8, entity="Secret Vault",
                      entity_kind="device", private=True, embed=False)
    with s.write() as conn:
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM entities")}
        conn.execute("UPDATE entities SET private=1 WHERE id=?", (ids["Secret Vault"],))
        conn.execute("INSERT INTO edges(src_id, dst_id, relation, weight, private) VALUES (?,?, 'works_on', 2.0, 0)",
                     (ids["Alice"], ids["Kitchen Remodel"]))
        conn.execute("INSERT INTO edges(src_id, dst_id, relation, weight, private) VALUES (?,?, 'owns', 1.0, 0)",
                     (ids["Alice"], ids["Garden Shed"]))
        conn.execute("INSERT INTO edges(src_id, dst_id, relation, weight, private) VALUES (?,?, 'hides', 1.0, 1)",
                     (ids["Alice"], ids["Router"]))
        conn.execute("INSERT INTO edges(src_id, dst_id, relation, weight, private) VALUES (?,?, 'links', 1.0, 0)",
                     (ids["Alice"], ids["Secret Vault"]))
    return s, tmp_path


def test_deterministic_positions_and_no_overlap(sample_store):
    s, _ = sample_store
    gm.clear_cache()
    a = gm.build_map(s, include_private=False)
    gm.clear_cache()
    b = gm.build_map(s, include_private=False)
    assert [(e["id"], e["x"], e["y"], e["radius"]) for e in a["entities"]] == [
        (e["id"], e["x"], e["y"], e["radius"]) for e in b["entities"]
    ]
    assert _no_overlaps(a["entities"]) is None


def test_kind_grouping_table_and_fallback():
    assert gm.group_of("Person") == "People"
    assert gm.group_of("agent") == "People"
    assert gm.group_of("project") == "Work"
    assert gm.group_of("Campaign") == "Work"
    assert gm.group_of("device") == "Things"
    assert gm.group_of("Location") == "Places"
    assert gm.group_of("unknown_kind_xyz") == "Things"
    assert gm.group_of(None) == "Things"


def test_privacy_hides_private_facts_entities_edges_and_counts(sample_store):
    s, _ = sample_store
    gm.clear_cache()
    shared = gm.build_map(s, include_private=False)
    full = gm.build_map(s, include_private=True)

    shared_names = {e["name"] for e in shared["entities"]}
    full_names = {e["name"] for e in full["entities"]}
    assert "Secret Vault" not in shared_names
    assert "Secret Vault" in full_names

    alice_shared = next(e for e in shared["entities"] if e["name"] == "Alice")
    alice_full = next(e for e in full["entities"] if e["name"] == "Alice")
    assert alice_shared["facts"] == 2
    assert alice_full["facts"] == 3
    assert shared["total_facts"] < full["total_facts"]
    assert shared["total_entities"] < full["total_entities"]
    assert len(shared["links"]) == 2
    assert len(full["links"]) == 4


def test_cache_and_invalidation(sample_store):
    s, _ = sample_store
    gm.clear_cache()
    first = gm.build_map(s, include_private=False)
    second = gm.build_map(s, include_private=False)
    assert first["cached"] is False
    assert second["cached"] is True

    # Adding a fact invalidates cache
    s.add_observation("Alice bought a new ceramic mug", importance=5, entity="Alice",
                      entity_kind="person", embed=False)
    third = gm.build_map(s, include_private=False)
    assert third["cached"] is False
    assert third["total_facts"] == first["total_facts"] + 1


def test_cap_omits_smallest_entities(sample_store):
    s, _ = sample_store
    gm.clear_cache()
    capped = gm.build_map(s, include_private=False, max_entities=3)
    assert len(capped["entities"]) == 3
    assert capped["omitted"] == capped["total_entities"] - 3


def test_recall_preview_matches_hook_for_ten_messages(sample_store):
    s, ws = sample_store
    messages = [
        "Alice chamomile tea",
        "Alice Tuesdays",
        "Garden Shed padlock",
        "Kitchen Remodel oak",
        "Router portal",
        "Mystery gadget batteries",
        "private surprise gift attic",
        "thanks",
        "ok sounds good",
        "unrelated astrophysics question",
    ]
    with s.read() as conn:
        before_seen = dict(conn.execute("SELECT id, last_seen_at FROM entities").fetchall())
        before_rc = dict(conn.execute("SELECT id, reinforcement_count FROM observations").fetchall())

    env = {k: v for k, v in os.environ.items() if not k.startswith(("KARAKOS_RECALL", "KARAKOS_SHARD"))}
    env["WORKSPACE_ROOT"] = str(ws)
    for msg in messages:
        status, preview = gm.handle_recall_preview({"message": msg}, ws / "data")
        assert status == 200
        proc = subprocess.run(
            ["python3", str(HOOK_SCRIPT)],
            input=json.dumps({"prompt": msg}),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert proc.returncode == 0
        if proc.stdout.strip():
            hook_ctx = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
            expected = f"[ACTIVE RECALL]\n\n{preview['rendered']}"
            assert hook_ctx == expected, f"Mismatch for {msg!r}"
        else:
            assert preview["rendered"] == "", f"Preview non-empty for {msg!r}"

    with s.read() as conn:
        after_seen = dict(conn.execute("SELECT id, last_seen_at FROM entities").fetchall())
        after_rc = dict(conn.execute("SELECT id, reinforcement_count FROM observations").fetchall())
    assert after_seen == before_seen
    assert after_rc == before_rc


@pytest.mark.slow
def test_large_graph_map_under_two_seconds_no_overlap(tmp_path):
    gm.clear_cache()
    s = open_graph(tmp_path / "data", create=True)
    with s.write() as conn:
        ents = [
            (
                i,
                f"Entity {i}",
                f"entity {i}",
                ("person", "project", "device", "location")[i % 4],
                5.0,
                "2026-12-01T00:00:00Z",
                "2026-12-01T00:00:00Z",
            )
            for i in range(1, 3001)
        ]
        conn.executemany(
            "INSERT INTO entities(id, name, name_norm, kind, importance, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ents,
        )
        rng = random.Random(42)
        obs = [
            (
                i,
                "fact",
                f"Fact {i} about topic {i % 50}",
                1 + int((rng.random() ** 2.2) * 3000),
                5.0,
                "write",
                f"2026-12-{(i % 28) + 1:02d}T12:00:00Z",
                "2026-12-01T00:00:00Z",
            )
            for i in range(1, 20001)
        ]
        conn.executemany(
            "INSERT INTO observations(id, kind, content, entity_id, importance, source, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            obs,
        )
        edges = set()
        while len(edges) < 4000:
            a, b = rng.randint(1, 3000), rng.randint(1, 3000)
            if a != b:
                edges.add((min(a, b), max(a, b), "related", 1.0))
        conn.executemany(
            "INSERT INTO edges(src_id, dst_id, relation, weight) VALUES (?,?,?,?)",
            list(edges),
        )

    t0 = time.monotonic()
    res = gm.build_map(s, include_private=False)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0, f"map took {elapsed:.3f}s (limit 2.0s)"
    assert len(res["entities"]) == 3000
    assert res["total_facts"] == 20000
    assert res["omitted"] == 0
    assert _no_overlaps(res["entities"]) is None
