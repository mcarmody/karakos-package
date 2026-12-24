"""The `private` flag: storage, every read path, and the channel audience."""
import asyncio
import json
import sqlite3

import pytest

from conftest import PACKAGE_ROOT, import_script
from lib.graph import browse, consolidate, entity_dedup, schema
from lib.graph import tools as gt
from lib.graph.recall import recall, top_facts
from lib.graph.store import GraphStore, open_graph
from tests.graph.helpers import FakeTextEmbedding, blob, install_fastembed
from tests.graph.helpers import _fresh_embedder, store  # noqa: F401  (fixtures)

PUBLIC = "the workshop opens at nine"
SECRET = "the workshop safe code is zorblax"


def mem(store, private_turn=False, **kw):
    return gt.memory_tool(kw, store, "tester", include_private=private_turn)


def gr(store, private_turn=False, **kw):
    return gt.graph_tool(kw, store, "tester", include_private=private_turn)


def rows(store, sql, *args):
    with store.read() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def flag(store, table, row_id):
    return rows(store, f"SELECT private FROM {table} WHERE id=?", row_id)[0]["private"]


def audits(store):
    return [(r["target_type"], r["target_id"], json.loads(r["detail"]))
            for r in rows(store, "SELECT * FROM memory_audit WHERE action='set_private' "
                                 "ORDER BY id")]


def add(store, content, **kw):
    kw.setdefault("embed", False)
    return store.add_observation(content, **kw)[0]


def texts(result):
    return {r.get("content") or r.get("text") for r in result["results"]}


# -- upgrade -----------------------------------------------------------------

def old_graph(tmp_path):
    """A graph built with the DDL as it was before the flag."""
    ddl = (schema.DDL.replace("  private INTEGER NOT NULL DEFAULT 0,\n", "")
           .replace(",\n  private INTEGER NOT NULL DEFAULT 0\n", "\n"))
    assert "private" not in ddl
    path = tmp_path / "memory" / "graph.db"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.executescript(ddl)
    conn.execute(schema.AUDIT_DDL)
    conn.execute("INSERT INTO meta VALUES ('graph_schema', '1')")
    conn.execute("INSERT INTO entities(id, name, name_norm) VALUES (1, 'Den', 'den')")
    conn.execute("INSERT INTO entities(id, name, name_norm) VALUES (2, 'Shed', 'shed')")
    conn.execute("INSERT INTO edges(src_id, dst_id, relation) VALUES (1, 2, 'near')")
    conn.execute("INSERT INTO observations(kind, content, entity_id) VALUES ('fact', ?, 1)",
                 (PUBLIC,))
    conn.commit()
    conn.close()
    return open_graph(tmp_path, create=False)


def columns(store):
    return [t for t in schema.PRIVATE_TABLES
            if "private" in {r["name"] for r in rows(store, f"PRAGMA table_info({t})")}]


def test_old_graph_reads_without_altering_then_upgrades_on_first_write(tmp_path):
    s = old_graph(tmp_path)
    for mode in ("recent", "keyword"):
        assert texts(recall(s, "workshop", mode=mode)) == {PUBLIC}
    assert [f["content"] for f in top_facts(s)] == [PUBLIC]
    assert [n["name"] for n in s.neighbors(1)] == ["Shed"]
    assert browse.handle("observations", {}, tmp_path)[1]["observations"][0]["private"] is False
    assert browse.handle("entities", {}, tmp_path)[1]["entities"][0]["private"] is False
    assert browse.handle("entity", {}, tmp_path, 1)[1]["neighbors"][0]["private"] is False
    assert columns(s) == []

    add(s, "a new note")
    assert columns(s) == list(schema.PRIVATE_TABLES)
    for table in schema.PRIVATE_TABLES:
        assert {r["private"] for r in rows(s, f"SELECT private FROM {table}")} == {0}
    # no version bump: code at SCHEMA_VERSION 1 still accepts the file, and its
    # inserts (which do not name the column) get 0
    assert schema.SCHEMA_VERSION == 1
    s.check()
    with s.write() as conn:
        conn.execute("INSERT INTO observations(kind, content) VALUES ('fact', 'from old code')")
    assert rows(s, "SELECT private FROM observations WHERE content='from old code'")[0][
        "private"] == 0


def test_ensure_schema_upgrades_an_old_graph(tmp_path):
    s = old_graph(tmp_path)
    open_graph(tmp_path, create=True)
    assert columns(s) == list(schema.PRIVATE_TABLES)


def test_dry_run_consolidation_leaves_an_old_graph_alone(tmp_path):
    s = old_graph(tmp_path)
    stats = consolidate.run(s, messages_dir=tmp_path, dry_run=True)
    assert stats["errors"] == {}
    assert columns(s) == []


# -- reads -------------------------------------------------------------------

@pytest.fixture
def mixed(store):
    """One public fact, one private one, both about the same public entity."""
    add(store, PUBLIC, entity="Workshop", importance=5)
    add(store, SECRET, entity="Workshop", importance=9, private=True)
    return store


@pytest.mark.parametrize("query,mode", [
    ("workshop", "recent"),            # recent
    ("", "auto"),                      # empty query
    ("workshop safe", "keyword"),      # FTS
    ("orksho", "keyword"),             # substring fallback
    ("Workshop", "keyword"),           # entity name
])
def test_private_fact_needs_include_private(mixed, query, mode):
    shared = recall(mixed, query, mode=mode)
    assert texts(shared) == {PUBLIC}
    assert [r["private"] for r in shared["results"]] == [False]
    private = recall(mixed, query, mode=mode, include_private=True)
    assert texts(private) == {PUBLIC, SECRET}
    assert {r["content"]: r["private"] for r in private["results"]} == {PUBLIC: False,
                                                                       SECRET: True}


def test_private_keyword_signals_come_from_fts_and_substring(mixed):
    """Guards the two paths above: the FTS query sits in a try that would hide a
    bad filter behind the substring fallback."""
    fts = recall(mixed, "workshop opens", mode="keyword")["results"]
    assert fts[0]["signals"]["kw"] == 1.0
    sub = recall(mixed, "orksho", mode="keyword")["results"]
    assert sub[0]["signals"]["kw"] == 0.5


def test_vector_scan_filters(store, monkeypatch):
    install_fastembed(monkeypatch, FakeTextEmbedding, {})
    add(store, PUBLIC, embed=True)
    add(store, SECRET, private=True, embed=True)
    shared = recall(store, "anything at all")
    assert shared["mode"] == "hybrid" and texts(shared) == {PUBLIC}
    assert texts(recall(store, "anything at all", include_private=True)) == {PUBLIC, SECRET}


def test_facts_recent_and_top_facts(mixed):
    add(mixed, "a quiet episode", kind="episode")
    add(mixed, "a sensitive episode", kind="episode", private=True)
    facts = mem(mixed, action="facts", query="workshop")["facts"]
    assert [f["content"] for f in facts] == [PUBLIC] and "private" not in facts[0]
    both = mem(mixed, True, action="facts", query="workshop")["facts"]
    assert {f["content"]: f.get("private", False) for f in both} == {PUBLIC: False, SECRET: True}
    assert [e["summary"] for e in mem(mixed, action="recent")["episodes"]] == ["a quiet episode"]
    assert len(mem(mixed, True, action="recent")["episodes"]) == 2
    assert [f["content"] for f in top_facts(mixed)] == [PUBLIC]
    assert [f["content"] for f in top_facts(mixed, include_private=True)] == [SECRET, PUBLIC]


@pytest.mark.parametrize("via", ["entity", "mention"])
def test_public_fact_on_a_private_entity_is_hidden_with_its_name(store, via):
    eid, _ = store.add_entity("Lantern", summary="lantern plans", private=True)
    if via == "entity":
        oid = add(store, "the lantern launch is in spring", entity="Lantern")
    else:
        oid = add(store, "the lantern launch is in spring")
        with store.write() as conn:
            conn.execute("INSERT INTO observation_mentions VALUES (?,?)", (oid, eid))
    for query in ("lantern launch", "Lantern", "antern laun"):
        shared = mem(store, action="recall", query=query)
        assert shared["results"] == [] and shared["entities"] == [], query
    assert top_facts(store) == []
    private = mem(store, True, action="recall", query="Lantern")
    assert private["results"][0]["id"] == oid and private["results"][0]["private"] is True
    assert private["entities"][0]["name"] == "Lantern"


def test_entity_argument_naming_a_private_entity_looks_unknown(store):
    store.add_entity("Lantern", private=True)
    add(store, "the lantern launch is in spring", entity="Lantern")
    unknown = mem(store, action="recall", query="launch", entity="Nobody")
    assert mem(store, action="recall", query="launch", entity="Lantern") == unknown
    assert recall(store, "launch", entity="Lantern") == recall(store, "launch", entity="Nobody")
    assert mem(store, True, action="recall", query="launch", entity="Lantern")["results"]


def test_a_public_entity_of_the_same_name_still_resolves(store):
    store.add_entity("Lantern", kind="project", private=True)
    public, _ = store.add_entity("Lantern", kind="thing")
    add(store, "a brass lantern hangs by the door", entity=public)
    got = recall(store, "brass", entity="Lantern")
    assert texts(got) == {"a brass lantern hangs by the door"}
    # and a shared write lands on it, not on the older private one
    w = mem(store, action="write", content="the lantern wick is new", subject="Lantern")
    r = mem(store, action="remember", content="the lantern glass is clean", subject="Lantern")
    edge = gr(store, action="add_edge", src="Lantern", dst="Door", relation="near")["id"]
    assert w["entity_id"] == public
    assert rows(store, "SELECT entity_id FROM observations WHERE id=?", r["id"]) == [
        {"entity_id": public}]
    assert rows(store, "SELECT src_id FROM edges WHERE id=?", edge) == [{"src_id": public}]


def test_private_edges_and_private_endpoints(store):
    store.add_edge("Workshop", "Shed", "near")
    store.add_edge("Workshop", "Vault", "holds", private=True)
    store.add_edge("Workshop", "Lantern", "stores")
    store.add_entity("Lantern", private=True)

    def edges(private_turn):
        out = mem(store, private_turn, action="recall", query="Workshop")
        return {e["to"] for ent in out["entities"] if ent["name"] == "Workshop"
                for e in ent["edges"]}

    assert edges(False) == {"Shed"}
    assert edges(True) == {"Shed", "Vault", "Lantern"}
    lantern = store.get_entity("Lantern")["id"]
    assert store.neighbors(lantern) == []
    assert store.neighbors(lantern, include_private=True)


# -- writes ------------------------------------------------------------------

def test_a_duplicate_write_raises_and_never_lowers(store):
    oid = add(store, SECRET)
    assert flag(store, "observations", oid) == 0
    assert add(store, SECRET, private=True) == oid
    assert add(store, SECRET) == oid
    assert flag(store, "observations", oid) == 1
    eid, _ = store.add_entity("Lantern")
    store.add_entity("Lantern", private=True)
    store.add_entity("Lantern")
    assert flag(store, "entities", eid) == 1
    edge = store.add_edge("Workshop", "Shed", "near")[0]
    store.add_edge("Workshop", "Shed", "near", private=True)
    store.add_edge("Workshop", "Shed", "near")
    assert flag(store, "edges", edge) == 1
    up = {"from": 0, "to": 1}
    assert audits(store) == [("observation", oid, up), ("entity", eid, up), ("edge", edge, up)]


def test_nothing_is_private_by_default(store):
    mem(store, action="write", content=SECRET, subject="Workshop")
    gr(store, action="add_edge", src="Workshop", dst="Shed", relation="near")
    for table in schema.PRIVATE_TABLES:
        assert {r["private"] for r in rows(store, f"SELECT private FROM {table}")} == {0}


def test_private_write_does_not_flag_the_subject_entity(store):
    w = mem(store, action="write", content=SECRET, subject="Workshop", private=True)
    assert flag(store, "observations", w["id"]) == 1
    assert flag(store, "entities", w["entity_id"]) == 0


@pytest.mark.parametrize("bad", ["true", 1, 0, []])
def test_non_boolean_private_is_an_error(store, bad):
    oid = add(store, PUBLIC)
    for out in (mem(store, action="write", content="x", private=bad),
                mem(store, action="remember", subject="A", content="x", private=bad),
                mem(store, action="set_private", id=oid, private=bad),
                gr(store, action="add_entity", name="A", private=bad),
                gr(store, action="add_edge", src="A", dst="B", relation="near", private=bad)):
        assert "boolean" in out["error"], out


def test_supersede_inherits(store):
    oid = add(store, SECRET, private=True)
    new = store.supersede_observation(oid, "the safe code changed", embed=False)
    assert flag(store, "observations", new) == 1


def test_supersede_keeps_a_fact_hidden_by_a_mention_hidden(store):
    eid, _ = store.add_entity("Lantern", private=True)
    oid = add(store, "launch is in spring")
    with store.write() as conn:
        conn.execute("INSERT INTO observation_mentions VALUES (?,?)", (oid, eid))
    mem(store, True, action="supersede", id=oid, text="launch is in summer")
    assert recall(store, "launch")["results"] == []
    assert texts(recall(store, "launch", include_private=True)) == {"launch is in summer"}


def test_set_private_needs_a_reason_to_lower_and_is_audited(store):
    oid = add(store, SECRET)
    assert mem(store, action="set_private", id=oid, private=True)["status"] == "ok"
    with pytest.raises(ValueError):
        store.set_private("observation", oid, False)
    with pytest.raises(ValueError):
        store.set_private("observation", oid, False, reason="   ")
    assert "reason" in mem(store, True, action="set_private", id=oid, private=False)["error"]
    assert flag(store, "observations", oid) == 1
    ok = mem(store, True, action="set_private", id=oid, private=False, reason="asked to")
    assert ok["private"] is False and flag(store, "observations", oid) == 0
    assert audits(store) == [("observation", oid, {"from": 0, "to": 1}),
                             ("observation", oid, {"from": 1, "to": 0})]
    eid, _ = store.add_entity("Lantern")
    edge = store.add_edge("Workshop", "Shed", "near")[0]
    for target, i in (("entity", eid), ("edge", edge)):
        assert mem(store, action="set_private", target=target, id=i, private=True)["status"] == "ok"
    assert flag(store, "entities", eid) == 1 and flag(store, "edges", edge) == 1


def test_shared_channel_actions_on_private_items_look_like_a_missing_id(store):
    oid = add(store, SECRET, private=True)
    eid, _ = store.add_entity("Lantern", private=True)
    edge = store.add_edge("Workshop", "Shed", "near", private=True)[0]
    missing = 999

    def same(call, real):
        got, none = call(real)["error"], call(missing)["error"]
        assert got.replace(str(real), str(missing)) == none, (got, none)

    same(lambda i: mem(store, action="forget", id=i), oid)
    same(lambda i: mem(store, action="supersede", id=i, text="new"), oid)
    for private in (True, False):  # including the lower-without-reason case
        same(lambda i: mem(store, action="set_private", id=i, private=private), oid)
    same(lambda i: mem(store, action="set_private", target="entity", id=i, private=True), eid)
    same(lambda i: mem(store, action="set_private", target="edge", id=i, private=True), edge)
    same(lambda i: gr(store, action="delete_entity", id=i), eid)
    same(lambda i: gr(store, action="merge_entities", **{"from": i, "into": "Shed"}), eid)
    same(lambda i: gr(store, action="add_edge", src=i, dst="Shed", relation="near"), eid)
    assert gr(store, action="delete_entity", name="Lantern")["error"].startswith("no entity")
    assert gr(store, action="delete_edge", src="Workshop", dst="Shed",
              relation="near")["error"] == "no such edge"
    assert flag(store, "observations", oid) == 1
    assert rows(store, "SELECT archived_at FROM observations WHERE id=?", oid)[0][
        "archived_at"] is None
    # an archived private row does not answer differently either
    store.forget_observation(oid)
    same(lambda i: mem(store, action="forget", id=i), oid)
    # and a private channel may act
    assert gr(store, True, action="delete_edge", src="Workshop", dst="Shed",
              relation="near")["status"] == "ok"


def test_shared_counts_leave_private_rows_out(store):
    store.add_edge("Workshop", "Shed", "near")
    store.add_edge("Workshop", "Vault", "holds", private=True)
    assert gr(store, action="delete_entity", name="Workshop")["edges_removed"] == 1
    store.add_edge("Bench", "Shed", "near")
    store.add_edge("Bench", "Vault", "holds", private=True)
    add(store, "a bench note", entity="Bench")
    add(store, "a hidden bench note", entity="Bench", private=True)
    out = gr(store, action="merge_entities", **{"from": "Bench", "into": "Door"})
    assert "error" in out  # Door does not exist yet
    store.add_entity("Door")
    out = gr(store, action="merge_entities", **{"from": "Bench", "into": "Door"})
    assert (out["observations"], out["edges"], out["edges_dropped"]) == (1, 1, 0)


def test_shared_write_matching_a_private_row_returns_none_of_its_fields(store):
    oid = add(store, SECRET, entity="Workshop", private=True, importance=9,
              confidence=0.1, domain="vault")
    w = mem(store, action="write", content=SECRET.upper(), subject="Workshop")
    assert set(w) == {"status", "id", "entity_id", "created", "embedded"}
    assert w["id"] == oid and w["created"] is False
    r = mem(store, action="remember", content=SECRET.upper(), subject="Workshop")
    assert (r["content"], r["confidence"], r["domain"]) == (SECRET.upper(), 0.8, "general")
    assert flag(store, "observations", oid) == 1

    store.add_edge("Workshop", "Shed", "near", weight=4, private=True)
    e = gr(store, action="add_edge", src="Workshop", dst="Shed", relation="near")
    assert set(e) == {"id", "created", "weight"} and e["weight"] == 1.0

    eid, _ = store.add_entity("Lantern", summary="short", private=True)
    out = gr(store, action="add_entity", name="Lantern", kind="thing",
             summary="a much longer summary from a shared channel")
    assert out == {"id": eid, "created": False}
    assert store.get_entity(eid)["summary"] == "short"


# -- merges ------------------------------------------------------------------

def test_merge_entities_keeps_the_higher_flag(store):
    store.add_edge("Old", "Shed", "near", private=True)
    keep = store.add_edge("New", "Shed", "near")[0]
    old = store.get_entity("Old")["id"]
    store.set_private("entity", old, True)
    new = store.get_entity("New")["id"]
    store.merge_entities("Old", "New")
    assert flag(store, "entities", new) == 1
    assert flag(store, "edges", keep) == 1
    assert ("entity", new, {"from": 0, "to": 1}) in audits(store)
    assert ("edge", keep, {"from": 0, "to": 1}) in audits(store)


def test_merging_a_public_entity_into_a_private_one_stays_private(store):
    store.add_entity("Old")
    new, _ = store.add_entity("New", private=True)
    store.merge_entities("Old", "New")
    assert flag(store, "entities", new) == 1


def test_entity_dedup_keeps_the_higher_flag(store):
    keep, _ = store.add_entity("Alex Stone", kind="person")
    drop, _ = store.add_entity("Alex Stonne", kind="person", private=True)
    add(store, "likes tea", entity=keep)
    for eid in (keep, drop):
        store.set_embedding("entities", eid, blob(1.0))
    assert entity_dedup.run(store, live=True)["merged"] == 1
    assert flag(store, "entities", keep) == 1


def test_consolidation_dedup_keeps_the_higher_flag_and_mentions(store, tmp_path):
    hidden, _ = store.add_entity("Lantern", private=True)
    win = add(store, "Launch is in spring", importance=9)
    lose = add(store, "launch is in autumn", importance=3)
    mentioned = add(store, "door is red", importance=9)
    other = add(store, "door is crimson", importance=3)
    with store.write() as conn:
        conn.execute("UPDATE observations SET content=? WHERE id=?", ("launch is in spring", lose))
        conn.execute("UPDATE observations SET private=1 WHERE id=?", (lose,))
        conn.execute("UPDATE observations SET content=? WHERE id=?", ("Door is red", other))
        conn.execute("INSERT INTO observation_mentions VALUES (?,?)", (other, hidden))
    stats = consolidate.run(store, messages_dir=tmp_path, score_fn=lambda s: 5.0)
    assert stats["errors"] == {} and stats["dedup"]["merged"] == 2
    assert flag(store, "observations", win) == 1
    assert flag(store, "observations", mentioned) == 0  # hidden through the mention
    assert recall(store, "door launch")["results"] == []
    assert ("observation", win, {"from": 0, "to": 1}) in audits(store)


def test_browse_rows_carry_the_flag_and_do_not_filter(store, tmp_path):
    add(store, SECRET, entity="Workshop", private=True)
    store.add_edge("Workshop", "Shed", "near", private=True)
    store.add_entity("Workshop", private=True)
    data = store.path.parent.parent
    assert browse.handle("observations", {}, data)[1]["observations"][0]["private"] is True
    by_name = {e["name"]: e["private"]
               for e in browse.handle("entities", {}, data)[1]["entities"]}
    assert by_name == {"Workshop": True, "Shed": False}
    one = browse.handle("entity", {}, data, store.get_entity("Workshop")["id"])[1]
    assert one["entity"]["private"] is True and one["neighbors"][0]["private"] is True


# -- the server: audience, spawn, turns --------------------------------------

def write_channels(h, **doc):
    (h.workspace / "config" / "channels.json").write_text(json.dumps(
        {"channels": {"den": {"id": "111"}, "hall": {"id": "222"}}, **doc}))


async def audience(h, shard="a", headers=None):
    resp = await h.client.get(f"/agents/{shard}/audience",
                              headers=h._headers() if headers is None else headers)
    return resp.status, await resp.json()


def turn_on(h, *channel_ids):
    import turn_loop
    h.module.STATE.active_turns["a"] = turn_loop.TurnBatch(
        shard="a", rows=[{"channel_id": c} for c in channel_ids], message_ids=[],
        channel_id=channel_ids[0] if channel_ids else "0", content="")


def test_audience_route(harness):
    h = harness(agents=["a"])

    async def scenario():
        async with h:
            write_channels(h, private_channels=["111", "333"])

            async def private(*channel_ids):
                turn_on(h, *channel_ids)
                status, body = await audience(h)
                assert status == 200
                return body["private"]

            assert await private("111") is True
            assert await private("111", "333") is True     # a DM id needs no mapping
            assert await private("222") is False           # shared
            assert await private("999") is False           # unlisted
            assert await private("0") is False             # no channel
            assert await private("111", "222") is False    # mixed batch
            assert await private() is False                # a turn with no rows
            h.module.ux_threads["444"] = "111"
            h.module.ux_threads["555"] = "222"
            assert await private("444") is True            # thread of a private channel
            assert await private("555") is False
            for bad in ("111", {"111": True}, ["111", 222], None):
                write_channels(h, private_channels=bad)
                assert await private("111") is False, bad
            write_channels(h)
            assert await private("111") is False
            (h.workspace / "config" / "channels.json").write_text("{nope")
            assert await private("111") is False

            write_channels(h, private_channels=["111"])
            h.module.STATE.active_turns.clear()
            assert await audience(h) == (200, {"private": False})   # no active turn
            assert await audience(h, "nobody") == (200, {"private": False})
            turn_on(h, "111")
            assert (await audience(h, headers={}))[0] == 401

    asyncio.run(scenario())


def test_turn_is_visible_before_its_line_is_written(harness):
    """The recall hook runs when the CLI gets the line, so the turn it asks
    about must already be there."""
    h = harness(agents=["a"])
    seen = []

    async def scenario():
        async with h:
            write_channels(h, private_channels=["111"])
            mod = h.module
            real = mod.send_to_agent

            async def spy(shard, content, message_ids):
                seen.append((await audience(h, shard))[1])
                return await real(shard, content, message_ids)

            mod.send_to_agent = spy
            h.script(default={"text": "ok"})
            await h.send("a", "x", channel_id="111")
            await h.wait_idle("a")
            await h.send("a", "y", channel_id="222")
            await h.wait_idle("a")
            assert (await audience(h))[1] == {"private": False}

    asyncio.run(scenario())
    assert seen == [{"private": True}, {"private": False}]


def test_another_channels_row_is_not_steered_into_a_private_turn(harness):
    h = harness(agents=["a"], steering={"coalesce_ms": 0})
    h.script(rules=[{"match": "A-msg", "step": {
        "text": "done", "tools": [{"name": "Bash", "input": {"command": "sleep"}, "ms": 1500}]}}])

    async def scenario():
        async with h:
            write_channels(h, private_channels=["111"])
            await h.send("a", "A-msg", channel_id="111")
            turns = h.module.STATE.active_turns
            await h.wait_for(lambda: "a" in turns and turns["a"].phase == "streaming")
            await h.send("a", "B-msg", channel_id="222")
            await asyncio.sleep(0.1)
            assert (await audience(h))[1] == {"private": True}
            assert h.module.STATE.steered_total.get("a", 0) == 0
            await h.wait_idle("a", timeout=10)
            assert len(h.results("a")) == 2

    asyncio.run(scenario())


def test_spawn_never_loads_private_facts(harness):
    h = harness(agents=["a"])

    async def scenario():
        async with h:
            s = open_graph(h.workspace / "data", create=True)
            add(s, PUBLIC)
            add(s, SECRET, private=True)
            block = h.module.load_stored_facts("a")
            assert PUBLIC in block and SECRET not in block

    asyncio.run(scenario())


def test_handoff_private_section_only_for_an_all_private_shard(harness):
    from lib.shards import ShardSpec
    h = harness(agents=["a"])

    async def scenario():
        async with h:
            write_channels(h, private_channels=["111"])
            mod = h.module
            mod.reload_channels_config()  # names resolve from the loaded config
            passed = []
            real = mod.sp_lib.consume_handoff

            def spy(*args, **kw):
                passed.append(kw.get("include_private"))
                return real(*args, **kw)

            mod.sp_lib.consume_handoff = spy
            original = mod.effective_specs
            try:
                for channels in ((), ("den",), ("111",), ("den", "hall"), ("den", "gone")):
                    mod.effective_specs = lambda c=channels: [ShardSpec("a", "a", c, True)]
                    await mod.restart_agent("a")
            finally:
                mod.effective_specs = original
                mod.sp_lib.consume_handoff = real
            assert passed == [False, True, True, False, False]

    asyncio.run(scenario())


# -- the tools server ---------------------------------------------------------

@pytest.fixture
def tools_server(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("KARAKOS_AGENT", "a")
    monkeypatch.setenv("KARAKOS_SHARD", "a-2")
    s = open_graph(tmp_path / "data", create=True)
    add(s, PUBLIC)
    add(s, SECRET, private=True)
    return import_script("tools-server", file_path=PACKAGE_ROOT / "mcp" / "tools-server.py")


@pytest.mark.parametrize("answer,found", [
    ((200, {"private": True}), {PUBLIC, SECRET}),
    ((200, {"private": False}), {PUBLIC}),
    ((200, {"private": "true"}), {PUBLIC}),
    ((401, {"private": True}), {PUBLIC}),
    ((0, {"error": "refused"}), {PUBLIC}),
    (OSError("boom"), {PUBLIC}),
])
def test_tools_server_asks_the_audience_on_every_call(tools_server, monkeypatch, answer, found):
    asked = []

    def fake(method, path, payload=None, timeout=15.0):
        asked.append((method, path))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(tools_server, "agent_server_request", fake)
    for _ in range(2):
        out = tools_server.handle_core_tool("memory", {"action": "recall", "query": "workshop",
                                                       "mode": "keyword"})
        assert texts(out) == found
    tools_server.handle_core_tool("graph", {"action": "add_entity", "name": "Shed"})
    assert asked == [("GET", "/agents/a-2/audience")] * 3


def test_tools_server_without_a_shard_is_shared(tools_server, monkeypatch):
    monkeypatch.setattr(tools_server, "KARAKOS_SHARD", "")
    monkeypatch.setattr(tools_server, "agent_server_request",
                        lambda *a, **k: (200, {"private": True}))
    assert tools_server.turn_is_private() is False


def test_load_last_follows_the_callers_audience(tools_server, monkeypatch, tmp_path):
    d = tmp_path / "data" / "handoff"
    d.mkdir(parents=True)
    (d / "other.md").write_text("open thread\n\n## Private\nthe safe code")
    asked = []
    for private in (False, True):
        monkeypatch.setattr(tools_server, "agent_server_request",
                            lambda m, p, *a, v=private, **k: asked.append(p)
                            or (200, {"private": v}))
        out = tools_server.handle_core_tool("session", {"action": "load_last",
                                                        "agent": "other"})
        assert ("safe code" in out["summary"]) is private
        assert out["summary"].startswith("open thread")
    assert asked == ["/agents/a-2/audience"] * 2  # the caller, not the note's shard
