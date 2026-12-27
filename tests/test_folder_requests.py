"""lib/folder_requests.py: the store's rules, the app's file, the card and the two tools."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import folder_requests as fr  # noqa: E402

from conftest import import_script  # noqa: E402

T0 = 1_800_000_000.0
HOUR, DAY = 3600, 86400


def connect(path):
    conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
    fr.ensure_schema(conn)
    return conn


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "s.db")
    yield conn
    conn.close()


def ask(conn, agent="main", folder="Recipes", level="look", owner=False, now=T0,
        reason="I need the recipes."):
    return fr.create(conn, agent=agent, shard=agent, channel="general", channel_id="5",
                     computer="Studio computer", reason=reason, level=level, folder=folder,
                     owner_turn=owner, now=now)


def refuse(conn, folder="Recipes", now=T0):
    _, row = ask(conn, folder=folder, now=now, owner=True)
    assert fr.settle(conn, row["id"], "refused", now) == "ok"
    return row


# -- the store ----------------------------------------------------------------

def test_a_request_is_stored_with_a_ten_hex_id(db):
    outcome, row = ask(db)
    assert outcome == "created"
    assert len(row["id"]) == 10 and int(row["id"], 16) >= 0
    assert (row["state"], row["folder"], row["level"]) == ("pending", "Recipes", "look")
    assert row["expires_at"] == T0 + DAY


def test_two_answers_at_the_same_time_give_one_result(tmp_path):
    path = tmp_path / "s.db"
    main = connect(path)
    others = [connect(path), connect(path)]
    for round_no in range(25):
        _, row = ask(main, folder=f"Folder {round_no}")
        barrier, results = threading.Barrier(2), {}

        def answer(conn, state):
            barrier.wait()
            results[state] = fr.settle(conn, row["id"], state, T0 + 1)

        threads = [threading.Thread(target=answer, args=(others[0], "refused")),
                   threading.Thread(target=answer, args=(others[1], "failed"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(results.values()) == ["finished", "ok"]
        winner = next(state for state, r in results.items() if r == "ok")
        assert fr.get(main, row["id"], T0 + 2)["state"] == winner


def test_a_final_state_never_changes(db):
    _, row = ask(db)
    assert fr.settle(db, row["id"], "allowed", T0, name="Recipes", mount="Recipes",
                     level="look") == "ok"
    for state in ("refused", "failed", "expired", "withdrawn"):
        assert fr.settle(db, row["id"], state, T0 + 1) == "finished"
    assert fr.get(db, row["id"], T0 + 3 * DAY)["state"] == "allowed"
    assert fr.settle(db, "0000000000", "refused", T0) == "unknown"


def test_a_request_ends_after_24_hours_when_anything_reads_it(db):
    _, row = ask(db)
    assert fr.get(db, row["id"], T0 + DAY - 1)["state"] == "pending"
    assert [r["id"] for r in fr.pending(db, T0 + DAY - 1)] == [row["id"]]
    assert fr.pending(db, T0 + DAY) == []
    ended = fr.get(db, row["id"], T0 + DAY)
    assert (ended["state"], ended["settled_at"]) == ("expired", T0 + DAY)


def test_an_answer_after_24_hours_is_too_late(db):
    _, row = ask(db)
    assert fr.settle(db, row["id"], "refused", T0 + DAY + 1) == "finished"
    assert fr.get(db, row["id"], T0 + DAY + 1)["state"] == "expired"


def test_after_a_refusal_the_same_name_is_refused_for_7_days(db):
    refuse(db)
    for spelling in ("Recipes", "  recipes ", "RECIPES", "Re\u200bcipes"):
        assert ask(db, folder=spelling, now=T0 + 6 * DAY)[0] == "refused_recently", spelling
    assert ask(db, agent="garden", folder="Recipes", now=T0 + DAY)[0] == "refused_recently"
    assert ask(db, folder="Photos", now=T0 + DAY)[0] == "created"


def test_the_refusal_ends_after_7_days(db):
    refuse(db)
    assert ask(db, now=T0 + 7 * DAY - 1)[0] == "refused_recently"
    assert ask(db, now=T0 + 7 * DAY + 1)[0] == "created"


def test_the_owners_own_message_lifts_the_refusal(db):
    refuse(db)
    assert ask(db, owner=False, now=T0 + HOUR)[0] == "refused_recently"
    assert ask(db, owner=True, now=T0 + HOUR)[0] == "created"


def test_no_name_is_a_name_of_its_own(db):
    refuse(db, folder=None)
    assert ask(db, folder=None, now=T0 + HOUR)[0] == "refused_recently"
    assert ask(db, folder="Recipes", now=T0 + HOUR)[0] == "created"


def test_an_expired_or_failed_request_does_not_hold_the_name(db):
    _, row = ask(db)
    assert fr.settle(db, row["id"], "failed", T0) == "ok"
    assert ask(db)[0] == "created"
    assert ask(db, now=T0 + 2 * DAY)[0] == "created"


def test_one_pending_request_for_each_agent_and_the_same_one_again(db):
    _, first = ask(db)
    outcome, again = ask(db, folder=" recipes", reason="Other words.")
    assert (outcome, again["id"]) == ("existing", first["id"])
    assert ask(db, folder="Photos")[0] == "agent_busy"
    assert ask(db, level="change")[0] == "agent_busy"


def test_at_most_3_pending_requests(db):
    for agent in ("a", "b", "c"):
        assert ask(db, agent=agent)[0] == "created"
    assert ask(db, agent="d")[0] == "too_many"
    assert len(fr.pending(db, T0)) == 3


def test_the_limit_holds_when_many_ask_at_once(tmp_path):
    path = tmp_path / "s.db"
    connect(path).close()
    conns = [connect(path) for _ in range(8)]
    barrier, outcomes = threading.Barrier(8), []

    def go(n):
        barrier.wait()
        outcomes.append(ask(conns[n], agent=f"agent{n}")[0])

    threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["created"] * 3 + ["too_many"] * 5


# -- text an agent wrote ------------------------------------------------------

def test_reason_and_name_lose_control_characters_and_direction_marks(db):
    _, row = ask(db, reason="Read\x07 the\n\u202erecipes\u2066 now\x1b[2J",
                 folder="Rec\u202eipes\x00")
    assert row["reason"] == "Read the recipes now[2J"
    assert row["folder"] == "Recipes"


def test_secrets_are_masked_in_reason_and_name(db):
    token = "ghp_" + "a1B2" * 9
    _, row = ask(db, reason=f"Use {token} for it", folder=token)
    assert token not in json.dumps(row)
    assert "[redacted]" in row["reason"] and "[redacted]" in row["folder"]


def test_two_masked_names_stay_two_names(db):
    one, two = "ghp_" + "a1B2" * 9, "ghp_" + "c3D4" * 9
    refuse(db, folder=one)
    assert ask(db, folder=two, now=T0 + 1)[0] == "created"


@pytest.mark.parametrize("reason", ["", "   ", "\u200b", "x" * 301, None, 7])
def test_a_bad_reason_is_refused(db, reason):
    with pytest.raises(fr.BadRequest):
        ask(db, reason=reason)


@pytest.mark.parametrize("folder", ["", " ", "x" * 81, "a/b", "a\\b", "a\uff0fb", "..", ".", 7])
def test_a_bad_name_is_refused(db, folder):
    with pytest.raises(fr.BadRequest):
        ask(db, folder=folder)


def test_the_longest_values_are_accepted(db):
    assert ask(db, reason="x" * 300, folder="y" * 80)[0] == "created"
    with pytest.raises(fr.BadRequest):
        ask(db, level="all")


# -- the app's file -----------------------------------------------------------

FOLDER = {"name": "Recipes", "mount": "Recipes", "level": "look", "under": "Documents",
          "since": "2026-12-19"}
FILE = {"kind": "vm", "computer": "Studio computer", "folders": [FOLDER]}


def write_file(workspace, content):
    (workspace / "data").mkdir(exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (workspace / "data" / "shared-folders.json").write_text(text, encoding="utf-8")


def test_the_file_is_read_fresh(tmp_path):
    write_file(tmp_path, FILE)
    assert [f["name"] for f in fr.read_shared(tmp_path)["folders"]] == ["Recipes"]
    write_file(tmp_path, {**FILE, "folders": []})
    assert fr.read_shared(tmp_path)["folders"] == []


DAMAGED = [
    "", "{", "[]", "null", "[" * 100000,
    {**FILE, "kind": "local"},
    {**FILE, "folders": {}},
    {**FILE, "computer": 4},
    {**FILE, "folders": [{**FOLDER, "mount": "../etc"}]},
    {**FILE, "folders": [{**FOLDER, "mount": ".ssh"}]},
    {**FILE, "folders": [{**FOLDER, "level": "all"}]},
    {**FILE, "folders": [{k: v for k, v in FOLDER.items() if k != "under"}]},
]


@pytest.mark.parametrize("content", DAMAGED, ids=range(len(DAMAGED)))
def test_a_damaged_file_shares_nothing(tmp_path, content):
    write_file(tmp_path, content)
    assert fr.read_shared(tmp_path) is None


def test_a_missing_file_shares_nothing(tmp_path):
    assert fr.read_shared(tmp_path) is None


# -- the card -----------------------------------------------------------------

def row_in(db, state, folder="Family photos", level="look"):
    _, row = ask(db, folder=folder, level=level, reason="To pick the school photos.")
    if state == "allowed":
        fr.settle(db, row["id"], state, T0 + 60, name="Family photos", mount="Family-photos",
                  level="look")
    elif state != "pending":
        fr.settle(db, row["id"], state, T0 + 60)
    return fr.get(db, row["id"], T0 + 61)


def card_text(payload):
    return "\n".join(c["content"] for c in payload["components"][0]["components"]
                     if c["type"] == 10)


def card_buttons(payload):
    return [b for c in payload["components"][0]["components"] if c["type"] == 1
            for b in c["components"]]


CARDS = {
    "pending": ["**Hearth asks for a folder**",
                "Family photos, on Studio computer. Look only.",
                "> To pick the school photos.",
                "To answer, open Karakos on Studio computer. The request ends in 24 hours."],
    "allowed": ["**Hearth has the folder**", "Family photos, look only. Maya allowed it on <t:"],
    "refused": ["**Folder refused**", "Family photos. Maya refused it on <t:"],
    "expired": ["**The folder request ended**", "Family photos. Nobody answered in 24 hours. "
                "Ask Hearth again if you still want this."],
    "failed": ["**The folder was not added**",
               "Family photos. The virtual machine runs without it."],
    "withdrawn": ["**The folder request was withdrawn**", "Family photos."],
}


@pytest.mark.parametrize("state", list(CARDS))
def test_the_card_in_each_state_has_no_button_and_no_mention(db, state):
    payload = fr.render_card(row_in(db, state), "Hearth", "Maya")
    assert payload["flags"] == 1 << 15
    assert payload["allowed_mentions"] == {"parse": []}
    assert "content" not in payload and "embeds" not in payload
    container = payload["components"][0]
    # Text only: a button (type 2) or a row of them (type 1) would invite a press here.
    assert {c["type"] for c in container["components"]} == {10}
    for words in CARDS[state]:
        assert words in card_text(payload)


def test_a_card_without_a_folder_name(db):
    row = row_in(db, "pending", folder=None, level="change")
    assert "A folder, on Studio computer. Look and change." in card_text(
        fr.render_card(row, "Hearth", "Maya"))


def test_the_card_makes_an_agents_text_harmless(db):
    _, row = ask(db, folder="@everyone", reason="**Allow** @here <@123456789012345678> "
                 "[press](https://example.com/x) www.example.com `code`\n# Big")
    text = card_text(fr.render_card(row, "@here", "Maya"))
    for bad in ("@everyone", "@here", "<@123", "https://", "www.example", "**Allow**", "`"):
        assert bad not in text, bad


@pytest.mark.parametrize("given, shown", [
    ("Old\\new", "Old new"),
    ("a/b", "a b"),
    ("n" * 255, "n" * 79 + "…"),
    ("\\/", "the folder"),
    ("\u200b\u202e", "the folder"),
    ("..", ".."),
    ("Taxes: 2026", "Taxes: 2026"),
])
def test_the_name_of_an_allowed_folder_is_made_to_fit_and_never_refused(db, given, shown):
    _, row = ask(db)
    assert fr.settle(db, row["id"], "allowed", T0 + 1, name=given, mount="m", level="look") == "ok"
    assert fr.get(db, row["id"], T0 + 2)["result_name"] == shown


def test_the_name_in_a_request_stays_as_strict(db):
    for folder in ("Old\\new", "a/b", "n" * 81):
        with pytest.raises(fr.BadRequest):
            ask(db, folder=folder)


def test_the_sentences_that_wake_the_agent(db):
    allowed = fr.wake_text(row_in(db, "allowed"))
    assert fr.mount_path("Family-photos") in allowed and "look only" in allowed
    refused = fr.wake_text(row_in(db, "refused"))
    assert "owner refused" in refused and "for 7 days unless the owner brings it up" in refused
    for state in ("expired", "failed"):
        row = fr.get(db, ask(db, agent=state, folder=state)[1]["id"], T0)
        row["state"] = state
        assert "\n" not in fr.wake_text(row)


def test_the_apps_list_is_at_most_32_kb():
    stops = [{"id": f"{n:010x}", "mount": "m" * 250, "done_at": None} for n in range(400)]
    requests = [{"id": "a" * 10, "reason": "é" * 300}]
    payload = fr.app_payload(requests, stops)
    assert len(json.dumps(payload).encode()) <= 32 * 1024
    assert payload["requests"] == requests and 0 < len(payload["stops"]) < 400


# -- the card with an address to answer at ------------------------------------

ADDRESS = "https://approve.example"
LINK = {"type": 2, "style": 5, "label": "Answer with passkey", "url": ADDRESS + "/"}


def test_a_waiting_card_has_one_link_once_an_address_is_set(db):
    _, row = ask(db, reason="To pick the school photos.")
    without = fr.render_card(fr.get(db, row["id"], T0 + 1), "Hearth", "Maya")
    assert card_buttons(without) == []
    assert "To answer, open Karakos on Studio computer." in card_text(without)

    fr.set_address(db, ADDRESS)
    payload = fr.render_card(fr.get(db, row["id"], T0 + 1), "Hearth", "Maya")
    assert [c["type"] for c in payload["components"][0]["components"]] == [10, 10, 1, 10]
    assert card_buttons(payload) == [LINK]
    # Nothing that a press would send to the bot.
    assert "custom_id" not in json.dumps(payload)
    assert card_text(payload).endswith("-# The request ends in 24 hours.")
    assert "open Karakos" not in card_text(payload)


@pytest.mark.parametrize("state", [s for s in CARDS if s != "pending"])
def test_a_finished_card_has_no_button_with_an_address(db, state):
    fr.set_address(db, ADDRESS)
    payload = fr.render_card(row_in(db, state), "Hearth", "Maya")
    assert {c["type"] for c in payload["components"][0]["components"]} == {10}
    assert ADDRESS not in json.dumps(payload)


@pytest.mark.parametrize("value", [
    "http://approve.example", "https://approve.example/", "https://approve.example/path",
    "https://user@approve.example", "https://approve.example?n=1", "https://approve.example#a",
    "javascript:alert(1)", "https://approve .example", " https://approve.example",
    "https://approve.example\n", "HTTPS://approve.example", "https://192.0.2.5",
    "https://[2001:db8::1]", "https://", "https://-a.example", "https://a..example",
    "https://approve.example:0", "https://approve.example:65536",
    "https://" + "a." * 124 + "example", "", 7, ["https://approve.example"],
], ids=repr)
def test_a_bad_address_is_refused_and_the_old_one_stays(db, value):
    fr.set_address(db, ADDRESS)
    with pytest.raises(fr.BadRequest):
        fr.set_address(db, value)
    _, row = ask(db)
    assert fr.get(db, row["id"], T0 + 1)["approve_address"] == ADDRESS


def test_the_longest_address_is_accepted():
    host = "a." * 122 + "example.a"     # 253 characters
    assert len(host) == 253
    for value in ("https://" + host, "https://approve.example:8443", None):
        assert fr.clean_address(value) == value


# -- the card worker ----------------------------------------------------------

class Discord:
    def __init__(self, db, answers=()):
        self.db, self.answers = db, list(answers)
        self.posts, self.edits, self.sleeps = [], [], []
        self.sender = fr.CardSender(load=self.load, save=self.save, post=self.post,
                                    edit=self.edit, sleep=self.sleep,
                                    render=lambda r: fr.render_card(r, "Hearth", "Maya"))

    async def load(self, rid):
        return fr.get(self.db, rid, T0 + 61)

    async def save(self, rid, mid, shown):
        fr.set_card(self.db, rid, mid, shown)

    async def sleep(self, delay):
        self.sleeps.append(delay)

    async def post(self, row, payload):
        self.posts.append(payload)
        status, retry = self.answers.pop(0) if self.answers else (200, None)
        return ("m1" if status == 200 else None), status, retry

    async def edit(self, row, payload):
        self.edits.append(payload)
        status, retry = self.answers.pop(0) if self.answers else (200, None)
        return status, retry

    async def run(self, rid):
        self.sender.kick(rid)
        await self.sender.tasks[rid]


def test_the_card_is_posted_once_and_the_same_message_is_edited(db):
    _, row = ask(db)

    async def go():
        discord = Discord(db)
        await discord.run(row["id"])
        await discord.run(row["id"])
        fr.settle(db, row["id"], "refused", T0 + 1)
        await discord.run(row["id"])
        return discord

    discord = asyncio.run(go())
    assert (len(discord.posts), len(discord.edits)) == (1, 1)
    assert discord.posts[0]["enforce_nonce"] is True
    assert fr.get(db, row["id"], T0 + 2)["card_shown"] == "refused"
    assert fr.cards_to_send(db, T0 + 2) == []


def test_a_waiting_card_is_edited_when_the_address_comes_and_goes(db):
    _, row = ask(db)

    async def go():
        discord = Discord(db)
        await discord.run(row["id"])
        assert card_buttons(discord.posts[0]) == []
        for address, edits in ((ADDRESS, 1), (ADDRESS, 1), ("https://other.example", 2),
                               (None, 3), (ADDRESS, 4)):
            fr.set_address(db, address)
            listed = fr.cards_to_send(db, T0 + 2)
            assert listed == ([row["id"]] if edits > len(discord.edits) else []), address
            await discord.run(row["id"])
            assert len(discord.edits) == edits, address
            assert fr.cards_to_send(db, T0 + 2) == [], address
            want = [address + "/"] if address else []
            assert [b["url"] for b in card_buttons(discord.edits[-1])] == want

        fr.settle(db, row["id"], "refused", T0 + 1)
        await discord.run(row["id"])
        assert card_buttons(discord.edits[-1]) == []
        fr.set_address(db, None)
        assert fr.cards_to_send(db, T0 + 3) == [], "a finished card does not change again"
        return discord

    discord = asyncio.run(go())
    assert (len(discord.posts), len(discord.edits)) == (1, 5)


def test_a_name_without_a_dot_is_not_linked_and_not_sent_again(db):
    fr.set_address(db, "https://studio")
    _, row = ask(db)

    async def go():
        discord = Discord(db)
        await discord.run(row["id"])
        await discord.run(row["id"])
        return discord

    discord = asyncio.run(go())
    assert card_buttons(discord.posts[0]) == [] and discord.edits == []
    assert fr.cards_to_send(db, T0 + 2) == []


@pytest.mark.parametrize("answers, calls, sleeps", [
    ([(500, None), (0, None)], 3, [3.0, 7.0]),
    ([(429, 1.5)], 2, [1.5]),
    ([(503, None)] * 9, 6, [3.0, 7.0, 15.0, 30.0, 60.0]),
    ([(403, None)], 1, []),
    ([(404, None)], 1, []),
])
def test_a_failed_edit_is_tried_again_as_the_turn_card_does(db, answers, calls, sleeps):
    _, row = ask(db)
    fr.set_card(db, row["id"], "m1", "pending")
    fr.settle(db, row["id"], "refused", T0 + 1)

    async def go():
        discord = Discord(db, answers)
        await discord.run(row["id"])
        return discord

    discord = asyncio.run(go())
    assert (len(discord.edits), discord.sleeps, discord.posts) == (calls, sleeps, [])
    gave_up = answers[0][0] in (403, 404)
    unsent = len(answers) > 5
    # Unsent stays listed for the next start; gone is never tried again.
    assert (row["id"] in fr.cards_to_send(db, T0 + 2)) is (unsent and not gave_up)


# -- the tools, without a server ----------------------------------------------

@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("KARAKOS_AGENT", "main")
    module = import_script("tools-server")
    module.WORKSPACE = tmp_path
    module.calls = []

    def request(method, path, payload=None, timeout=15.0):
        module.calls.append((method, path))
        return 200, {"requests": [{"id": "abc", "agent": "Hearth", "folder": "Photos",
                                   "level": "look", "asked_at": "2026-12-27T10:00:00Z"}]}

    module.agent_server_request = request
    return module


@pytest.mark.parametrize("content", [None, "{", {**FILE, "kind": "local"}])
def test_the_tools_say_so_when_nothing_is_shared(tools, content):
    if content is not None:
        write_file(tools.WORKSPACE, content)
    for result in (tools.shared_folders({}), tools.request_folder({"reason": "r"})):
        assert result == {"status": "unavailable", "message": fr.NOT_SHARING}
    assert tools.calls == []


def test_shared_folders_lists_mount_level_name_and_pending(tools):
    write_file(tools.WORKSPACE, FILE)
    result = tools.handle_core_tool("shared_folders", {})
    assert result["folders"] == [{"name": "Recipes", "mount": "Recipes", "level": "look",
                                  "path": fr.mount_path("Recipes")}]
    assert [p["folder"] for p in result["pending"]] == ["Photos"]


@pytest.mark.parametrize("args", [{"folder": "recipes "}, {"folder": "Recipes", "level": "look"}])
def test_a_folder_that_is_shared_already_is_returned_and_nothing_is_asked(tools, args):
    write_file(tools.WORKSPACE, FILE)
    result = tools.handle_core_tool("request_folder", {"reason": "r", **args})
    assert (result["status"], result["mount"]) == ("shared", "Recipes")
    assert tools.calls == []


def test_more_access_than_is_shared_is_asked_for(tools):
    write_file(tools.WORKSPACE, FILE)
    tools.request_folder({"reason": "r", "folder": "Recipes", "level": "change"})
    assert tools.calls, "look only does not cover change"


def test_both_tools_are_registered_and_in_the_templates(tools):
    names = [t["name"] for t in tools.CORE_TOOLS]
    assert "shared_folders" in names and "request_folder" in names
    primary = (ROOT / "agents" / "templates" / "primary.md").read_text()
    assert "`shared_folders` and `request_folder`" in primary
