"""lib/graph/map.py: the map's layout and privacy, and the recall preview."""
import json
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))  # turn_loop's imports
import turn_loop  # noqa: E402
from lib.graph import map as gm
from lib.graph.store import open_graph

HOOK_SCRIPT = Path(__file__).resolve().parents[2] / "system" / "hooks" / "inject-recall.py"


def overlaps(entities) -> list:
    out = []
    ordered = sorted(entities, key=lambda e: e["x"] - e["radius"])
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if b["x"] - b["radius"] > a["x"] + a["radius"]:
                break
            if math.hypot(a["x"] - b["x"], a["y"] - b["y"]) < a["radius"] + b["radius"]:
                out.append((a["id"], b["id"]))
    return out


def positions(built) -> dict:
    return {e["id"]: (e["x"], e["y"]) for e in built["entities"]}


def fill(store, entities=60, facts=600, links=90, seed=7):
    """An invented graph, written in bulk."""
    rng = random.Random(seed)
    at = "2026-12-01T00:00:00Z"
    kinds = ("person", "project", "device", "location", "a made-up kind")
    with store.write() as conn:
        conn.executemany(
            "INSERT INTO entities(id, name, name_norm, kind, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            [(i, f"Entity {i}", f"entity {i}", kinds[i % len(kinds)], at, at)
             for i in range(1, entities + 1)])
        conn.executemany(
            "INSERT INTO observations(id, kind, content, entity_id, created_at, updated_at) "
            "VALUES (?, 'fact', ?, ?, ?, ?)",
            [(i, f"fact {i} about topic {i % 50}",
              1 + int(rng.random() ** 2.2 * entities), at, at) for i in range(1, facts + 1)])
        pairs = set()
        while len(pairs) < links:
            a, b = rng.randint(1, entities), rng.randint(1, entities)
            if a != b:
                pairs.add((min(a, b), max(a, b)))
        conn.executemany("INSERT INTO edges(src_id, dst_id, relation) VALUES (?,?,'related')",
                         sorted(pairs))


@pytest.fixture(autouse=True)
def _fresh_cache():
    gm.clear_cache()


@pytest.fixture
def store(tmp_path):
    return open_graph(tmp_path / "data", create=True)


@pytest.fixture
def home(store):
    """A small graph with private facts, a private entity and a private edge."""
    def add(text, name, kind, **kw):
        eid = store.add_entity(name, kind)[0]
        return store.add_observation(text, entity=eid, embed=False, **kw)[0]

    add("Alice enjoys chamomile tea in the evening", "Alice", "person")
    add("Alice runs five miles on Tuesdays", "Alice", "person")
    add("Garden Shed padlock rotates in spring", "Garden Shed", "location")
    add("Kitchen Remodel uses white oak fronts", "Kitchen Remodel", "project")
    add("Router portal responds at 198.51.100.1", "Router", "device")
    add("Mystery gadget needs fresh batteries", "Gadget", "an unknown kind")
    add("the surprise present for Alice is in the attic", "Alice", "person", private=True)
    add("Secret Vault combination note", "Secret Vault", "device")
    for src, dst, private in (("Alice", "Kitchen Remodel", False), ("Alice", "Garden Shed", False),
                              ("Alice", "Router", True), ("Alice", "Secret Vault", False)):
        store.add_edge(src, dst, "has", private=private)
    with store.write() as conn:
        conn.execute("UPDATE entities SET private=1 WHERE name='Secret Vault'")
    return store


# -- layout -------------------------------------------------------------------

def test_same_data_same_positions_and_no_overlap(store):
    fill(store, entities=300, facts=3000, links=500)
    first = gm.build_map(store)
    gm.clear_cache()
    assert gm.build_map(store) == first
    assert overlaps(first["entities"]) == []


def test_a_new_fact_moves_little(store):
    fill(store, entities=300, facts=3000, links=500)
    before = gm.build_map(store)
    span = max(math.hypot(*p) for p in positions(before).values())
    moved = []
    for n in range(1, 13):                    # twelve single facts, one at a time
        store.add_observation(f"one more thing {n}", entity=n * 7, embed=False)
        after = gm.build_map(store)
        step = sorted(math.dist(positions(before)[i], p) for i, p in positions(after).items())
        moved.append((step[len(step) // 2], step[int(len(step) * 0.9)]))
        assert overlaps(after["entities"]) == []
        before = after
    assert sum(m == (0, 0) for m in moved) >= 6, moved      # usually nothing at all
    assert max(m[0] for m in moved) < span * 0.02, moved    # half the discs: under 2%
    assert max(m[1] for m in moved) < span * 0.08, moved    # nine in ten: under 8%


def test_linked_entities_sit_nearer_than_strangers(store):
    fill(store, entities=200, facts=800, links=200)
    built = gm.build_map(store)
    at = positions(built)
    linked = [math.dist(at[k["source"]], at[k["target"]]) for k in built["links"]]
    rng = random.Random(1)
    others = [math.dist(at[a], at[b]) for a, b in
              (rng.sample(sorted(at), 2) for _ in range(500))]
    assert sum(linked) / len(linked) < 0.75 * sum(others) / len(others)


@pytest.mark.parametrize("kind,group", [
    ("Person", "People"), ("agent", "People"), ("project", "Work"), ("Campaign", "Work"),
    ("device", "Things"), ("Location", "Places"), ("organization", "Places"),
    ("something nobody listed", "Things"), (None, "Things"),
])
def test_kinds_sort_into_four_groups(kind, group):
    assert gm.group_of(kind) == group


def test_the_largest_entities_are_sent_and_the_rest_counted(home):
    built = gm.build_map(home, include_private=True, max_entities=2)
    assert [e["name"] for e in built["entities"]][0] == "Alice"
    assert len(built["entities"]) == 2
    assert built["omitted"] == built["total_entities"] - 2 == 4
    assert all(k["source"] in positions(built) and k["target"] in positions(built)
               for k in built["links"])


# -- privacy ------------------------------------------------------------------

def test_the_shared_view_hides_private_facts_and_their_counts(home, tmp_path):
    status, shared = gm.handle_map({}, tmp_path / "data")          # the default
    assert status == 200
    full = gm.build_map(home, include_private=True)
    names = lambda m: {e["name"] for e in m["entities"]}           # noqa: E731
    facts = lambda m, n: next(e for e in m["entities"] if e["name"] == n)["facts"]  # noqa: E731
    assert names(full) - names(shared) == {"Secret Vault"}
    assert facts(shared, "Alice") == 2 and facts(full, "Alice") == 3
    assert (shared["total_facts"], full["total_facts"]) == (6, 8)
    assert (shared["total_entities"], full["total_entities"]) == (5, 6)
    assert (len(shared["links"]), len(full["links"])) == (2, 4)
    assert shared["omitted"] == 0
    text = json.dumps(shared)
    assert "Secret" not in text and "attic" not in text


def test_marking_private_takes_effect_on_the_next_request(home, tmp_path):
    before = gm.handle_map({}, tmp_path / "data")[1]
    with home.read() as conn:
        eid = conn.execute("SELECT id FROM entities WHERE name='Gadget'").fetchone()[0]
    home.set_private("entity", eid, True)        # changes no count and no timestamp
    after = gm.handle_map({}, tmp_path / "data")[1]
    assert after["total_entities"] == before["total_entities"] - 1
    assert "Gadget" not in json.dumps(after)


def test_a_mentioned_fact_counts_for_both_entities(home):
    with home.write() as conn:
        oid = conn.execute("SELECT id FROM observations WHERE content LIKE 'Router%'").fetchone()[0]
        gid = conn.execute("SELECT id FROM entities WHERE name='Gadget'").fetchone()[0]
        conn.execute("INSERT INTO observation_mentions VALUES (?, ?)", (oid, gid))
    built = gm.build_map(home)
    assert next(e for e in built["entities"] if e["name"] == "Gadget")["facts"] == 2
    assert built["total_facts"] == 6


def test_uninitialised_graph_is_a_503(tmp_path):
    assert gm.handle_map({}, tmp_path)[0] == 503
    assert gm.handle_recall_preview({"message": "hi"}, tmp_path)[0] == 503


# -- recall preview -----------------------------------------------------------

def rows(store):
    with store.read() as conn:
        return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")]
                for t in ("entities", "observations", "edges", "meta")}


TEN = ["what does Alice drink in the evening?", "when does Alice run?", "Garden Shed padlock",
       "what are the fronts in the kitchen remodel?", "router portal address",
       "do the gadget batteries need changing?", "where is the surprise present?", "thanks",
       "ok sounds good", "what is the distance to Europa?"]


def test_preview_equals_the_hook_for_ten_messages_and_counts_no_use(home, tmp_path):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("KARAKOS_RECALL", "KARAKOS_SHARD", "KARAKOS_AGENT"))}
    env["WORKSPACE_ROOT"] = str(tmp_path)
    before = rows(home)
    answered = 0
    for text in TEN:
        prompt = turn_loop.format_batch(
            [{"created_at": "2026-12-20 09:15:00", "channel": "general", "channel_id": "1001",
              "server": "2002", "author": "Alice", "author_id": "3003", "content": text,
              "attachments": None, "is_bot": False}], lambda raw: "")
        proc = subprocess.run([sys.executable, str(HOOK_SCRIPT)], env=env, text=True,
                              input=json.dumps({"prompt": prompt}), capture_output=True,
                              timeout=30)
        assert proc.returncode == 0
        hook = (json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
                if proc.stdout.strip() else "")
        status, preview = gm.handle_recall_preview({"message": text}, tmp_path / "data")
        assert status == 200
        expected = f"[ACTIVE RECALL]\n\n{preview['rendered']}" if preview["rendered"] else ""
        assert hook == expected, text
        answered += bool(hook)
    assert 5 <= answered < len(TEN)        # both kinds of answer were compared
    assert rows(home) == before


def test_preview_places_a_fact_on_its_dot(home, tmp_path):
    _, out = gm.handle_recall_preview(
        {"message": "chamomile", "include_private": True}, tmp_path / "data")
    fact = out["results"][0]
    assert fact["subject"] == "Alice" and fact["map_entity"] == fact["entity_id"]
    assert fact["place"] == 2          # two newer facts about Alice sit nearer the centre
    _, shared = gm.handle_recall_preview({"message": "chamomile"}, tmp_path / "data")
    assert shared["results"][0]["place"] == 1       # the private one is not counted


def test_preview_keeps_private_facts_out_unless_asked(home, tmp_path):
    ask = {"message": "where is the surprise present?"}
    assert gm.handle_recall_preview(ask, tmp_path / "data")[1]["results"] == []
    owner = gm.handle_recall_preview({**ask, "include_private": True}, tmp_path / "data")[1]
    assert [r["private"] for r in owner["results"]] == [True]


def test_preview_says_when_the_install_uses_its_own_recall_source(home, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "recall-source").write_text("operator block")
    _, out = gm.handle_recall_preview({"message": "chamomile"}, tmp_path / "data")
    assert out["override"] is True and out["results"] == []


@pytest.mark.parametrize("payload", [{}, {"message": 3}, {"message": "x" * 2001}, "text"])
def test_preview_rejects_bad_requests(home, tmp_path, payload):
    assert gm.handle_recall_preview(payload, tmp_path / "data")[0] == 400


# -- speed --------------------------------------------------------------------

@pytest.mark.slow
def test_three_thousand_entities_and_twenty_thousand_facts_in_two_seconds(store, tmp_path):
    fill(store, entities=3000, facts=20000, links=4000)
    for view in ({"include_private": "1"}, {}):       # the owner's view and the shared one
        gm.clear_cache()
        started = time.monotonic()
        status, built = gm.handle_map(view, tmp_path / "data")
        elapsed = time.monotonic() - started
        print(f"\nmap of 3,000 entities and 20,000 facts {view}: {elapsed:.2f}s")
        assert status == 200 and elapsed < 2.0
        assert len(built["entities"]) == 3000 and built["total_facts"] == 20000
        assert built["omitted"] == 0
        assert overlaps(built["entities"]) == []

    fill_more = 40
    with store.write() as conn:
        conn.executemany(
            "INSERT INTO entities(name, name_norm, kind) VALUES (?, ?, 'thing')",
            [(f"Extra {i}", f"extra {i}") for i in range(fill_more)])
    started = time.monotonic()
    built = gm.handle_map({"include_private": "1"}, tmp_path / "data")[1]
    assert time.monotonic() - started < 2.0
    assert len(built["entities"]) == 3000 and built["omitted"] == fill_more
