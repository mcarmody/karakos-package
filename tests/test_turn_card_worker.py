"""Timing of the checklist card: the worker, its limits and its retries.

A fake clock drives every wait, and Discord is a pair of functions: nothing
here sleeps for real or sends anything.
"""

import asyncio
import heapq
import json
import random
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PACKAGE_ROOT / "lib"))

import turn_card  # noqa: E402

CHANNEL = "555000555"


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start
        self._timers = []
        self._seq = 0

    def time(self):
        return self.now

    async def sleep(self, delay):
        future = asyncio.get_running_loop().create_future()
        self._seq += 1
        heapq.heappush(self._timers, (self.now + max(0.0, delay), self._seq, future))
        await future

    async def settle(self):
        for _ in range(30):
            await asyncio.sleep(0)

    async def advance(self, seconds):
        target = self.now + seconds
        await self.settle()
        while self._timers and self._timers[0][0] <= target:
            due, _, future = heapq.heappop(self._timers)
            self.now = max(self.now, due)
            if not future.done():
                future.set_result(None)
            await self.settle()
        self.now = target
        await self.settle()


class FakeDiscord:
    """Records requests. `plan` answers them in order (None: success);
    `gate` holds every request of one kind until it is set."""

    def __init__(self, clock):
        self.clock = clock
        self.posts = []
        self.edits = []
        self.plan = []
        self.post_gate = None
        self.edit_gate = None

    async def post(self, channel_id, payload):
        record = {"at": self.clock.now, "payload": payload, "status": None}
        self.posts.append(record)
        if self.post_gate is not None:
            await self.post_gate.wait()
        answer = self.plan.pop(0) if self.plan else None
        status, retry_after = answer or (200, None)
        record["status"] = status
        return ("msg-1" if status == 200 else None), status, retry_after

    async def edit(self, channel_id, message_id, payload):
        record = {"at": self.clock.now, "payload": payload, "status": None}
        self.edits.append(record)
        if self.edit_gate is not None:
            await self.edit_gate.wait()
        answer = self.plan.pop(0) if self.plan else None
        status, retry_after = answer or (200, None)
        record["status"] = status
        return status, retry_after

    def shown(self):
        """The text of the card as Discord last accepted it."""
        accepted = [r for r in self.posts + self.edits if r["status"] == 200]
        return text_of(accepted[-1]["payload"]) if accepted else ""


def text_of(payload):
    return json.dumps(payload["components"], ensure_ascii=False)


def make(clock, discord, **kw):
    return turn_card.TurnCardController(
        "t-worker", "main", CHANNEL,
        post_fn=discord.post, edit_fn=discord.edit,
        clock=clock.time, wall_clock=clock.time, sleep_fn=clock.sleep, **kw)


def start(coro):
    return asyncio.get_running_loop().create_task(coro)


# ---------------------------------------------------------------------------
# Five faults, one test each
# ---------------------------------------------------------------------------

def test_fault_429_on_a_timed_edit_still_sends_the_update():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        start(card.on_tool_call("first step"))
        await clock.advance(1)
        start(card.on_tool_call("second step"))
        discord.plan = [(429, 2.0)]
        await clock.advance(30)
        assert "second step" in discord.shown(), "the update after the 429 was never sent"

    asyncio.run(run())


def test_fault_change_during_an_edit_is_sent_too():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        start(card.on_tool_call("first step"))
        await clock.advance(6)
        discord.edit_gate = asyncio.Event()
        start(card.on_tool_call("second step"))
        await clock.advance(1)
        start(card.on_tool_call("third step"))
        await clock.advance(1)
        discord.edit_gate.set()
        await clock.advance(30)
        assert "third step" in discord.shown(), "a change made during an edit was never sent"

    asyncio.run(run())


def test_fault_turn_ending_during_the_first_post_still_finishes_the_card():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        discord.post_gate = asyncio.Event()
        start(card.on_tool_call("first step"))
        await clock.settle()
        start(card.finalize("done"))
        await clock.advance(10)
        discord.post_gate.set()
        await clock.advance(30)
        assert "**Done**" in discord.shown(), "the card still says Working"
        assert len(discord.posts) == 1

    asyncio.run(run())


def test_fault_a_slow_edit_does_not_hold_the_turn():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        start(card.on_tool_call("first step"))
        await clock.advance(6)
        discord.edit_gate = asyncio.Event()          # never set: Discord never answers
        call = start(card.on_tool_call("second step"))
        await clock.settle()
        assert call.done(), "on_tool_call waits for Discord: the turn stops reading"

    asyncio.run(run())


def test_fault_refused_checklist_update_changes_nothing():
    state = turn_card.TurnCardState(
        turn_id="t-refused", title="Old title",
        items=[turn_card.ChecklistItem("one"), turn_card.ChecklistItem("two")])
    before = state.to_dict()
    error = turn_card.apply_checklist_update(
        state, {"title": "New title", "start": 1, "done": 9}, now=1000.0)
    assert error is not None
    assert state.to_dict() == before, "a refused update changed the card"


# ---------------------------------------------------------------------------
# Pacing and retries
# ---------------------------------------------------------------------------

def test_many_calls_make_one_edit_in_5s_and_the_final_edit_is_at_once():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        await card.on_tool_call("step 1")
        await clock.settle()
        assert len(discord.posts) == 1 and discord.edits == []
        for i in range(2, 10):
            await clock.advance(0.2)
            await card.on_tool_call(f"step {i}")
        await clock.advance(10)
        assert [e["at"] for e in discord.edits] == [1005.0]
        assert "step 9" in discord.shown()
        await clock.advance(1)
        await card.on_tool_call("step 10")
        await card.finalize("done", wait=0)
        await clock.settle()
        assert discord.edits[-1]["at"] == clock.now
        assert "**Done**" in discord.shown()

    asyncio.run(run())


def test_retry_after_is_obeyed_and_nothing_is_lost():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        await card.on_tool_call("first")
        await clock.advance(6)
        discord.plan = [(429, 40.0)]
        await card.on_tool_call("second")
        await clock.advance(39)
        assert len(discord.edits) == 1
        await clock.advance(2)
        assert len(discord.edits) == 2 and "second" in discord.shown()

    asyncio.run(run())


@pytest.mark.parametrize("status", [429, 500, 0])
def test_a_failing_final_state_gets_five_more_tries_in_about_two_minutes(status):
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        await card.on_tool_call("first")
        await clock.settle()
        discord.plan = [(status, None)] * 20
        end = start(card.finalize("done"))
        await clock.advance(3)
        assert end.done(), "the answer waits at most 3 seconds"
        await clock.advance(600)
        times = [e["at"] - 1000.0 for e in discord.edits]
        assert len(times) == 6 and 90 <= times[-1] <= 150, times
        assert card.worker.done()

    asyncio.run(run())


@pytest.mark.parametrize("status", [403, 404])
def test_a_card_that_is_gone_is_left_alone_and_its_row_closed(status):
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        rows = []

        async def persist(state, db_status):
            rows.append(db_status)

        card = make(clock, discord, persist_fn=persist)
        await card.on_tool_call("first")
        await clock.advance(6)
        discord.plan = [(status, None)]
        await card.on_tool_call("second")
        await clock.advance(30)
        await card.on_tool_call("third")
        await card.finalize("done")
        await clock.advance(600)
        assert len(discord.edits) == 1
        assert rows == ["open", "closed"]

    asyncio.run(run())


def test_row_stays_open_until_the_final_state_has_arrived():
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        rows = []

        async def persist(state, db_status):
            rows.append((state.status, db_status, len(discord.edits)))

        card = make(clock, discord, persist_fn=persist)
        await card.on_tool_call("first")
        await clock.settle()
        discord.plan = [(500, None)]
        start(card.finalize("done"))
        await clock.advance(30)
        assert rows == [("working", "open", 0), ("done", "open", 0), ("done", "closed", 2)]

    asyncio.run(run())


def test_a_post_that_got_no_answer_is_repeated_safely_then_edited():
    """A lost connection may still have made the message: the repeat carries the
    same nonce, so Discord returns that message, which is then brought up to date."""
    async def run():
        clock = FakeClock()
        discord = FakeDiscord(clock)
        card = make(clock, discord)
        discord.plan = [(0, None)]
        await card.on_tool_call("first")
        await clock.advance(30)
        assert [p["payload"]["nonce"] for p in discord.posts] == ["t-worker", "t-worker"]
        assert all(p["payload"]["enforce_nonce"] for p in discord.posts)
        assert len(discord.edits) == 1
        assert "nonce" not in discord.edits[0]["payload"]

    asyncio.run(run())


@pytest.mark.parametrize("seed", range(25))
def test_200_random_changes_with_429_500_and_slow_answers(seed):
    class Flaky(FakeDiscord):
        def __init__(self, clock, rng):
            super().__init__(clock)
            self.rng = rng
            self.busy = 0

        async def _answer(self, log, payload):
            assert self.busy == 0, "two requests at once"
            self.busy += 1
            record = {"at": self.clock.now, "payload": payload, "status": None}
            log.append(record)
            if self.rng.random() < 0.3:
                await self.clock.sleep(self.rng.uniform(0.5, 9.0))
            roll = self.rng.random()
            status, retry_after = ((429, self.rng.uniform(0.2, 8.0)) if roll < 0.12 else
                                   (500, None) if roll < 0.24 else (200, None))
            record["status"] = status
            self.busy -= 1
            return status, retry_after

        async def post(self, channel_id, payload):
            status, retry_after = await self._answer(self.posts, payload)
            return ("msg-1" if status == 200 else None), status, retry_after

        async def edit(self, channel_id, message_id, payload):
            return await self._answer(self.edits, payload)

    async def run():
        rng = random.Random(seed)
        clock = FakeClock()
        discord = Flaky(clock, rng)
        card = make(clock, discord)
        for n in range(200):
            kind = rng.randrange(6)
            if kind == 0:
                await card.apply_checklist({"steps": [f"part {n}", "and the rest"], "start": 1})
            elif kind == 1:
                await card.apply_checklist({"add": f"extra {n}"})
            elif kind == 2:
                await card.set_waiting(f"question {n}?")
            elif kind == 3:
                await card.resume_working()
            else:
                await card.on_tool_call(f"call {n}")
            await clock.advance(rng.choice([0, 0.1, 0.5, 2.0, 7.0]))
        ended = clock.now
        end = start(card.finalize("done"))
        await clock.advance(3)
        assert end.done()
        await clock.advance(600)

        assert card.worker.done()
        made = [i for i, p in enumerate(discord.posts) if p["status"] == 200]
        assert made == [len(discord.posts) - 1], "never two posts"
        final = turn_card.render(card.state, clock.now)
        assert discord.edits[-1]["status"] == 200
        assert discord.edits[-1]["payload"] == final, "the last edit is not the last state"
        before = [r["at"] for r in discord.posts[-1:] + discord.edits if r["at"] < ended]
        gaps = [b - a for a, b in zip(before, before[1:])]
        assert all(g >= 5.0 - 1e-6 for g in gaps), min(gaps)

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Checklist updates and plain words
# ---------------------------------------------------------------------------

def _three():
    return turn_card.TurnCardState(
        turn_id="t-list", items=[turn_card.ChecklistItem(t) for t in ("one", "two", "three")])


def test_numbers_are_checked_against_the_list_as_it_will_be():
    state = _three()
    assert turn_card.apply_checklist_update(state, {"add": "four", "start": 4}, 1.0) is None
    assert [i.status for i in state.items] == ["pending"] * 3 + ["active"]
    before = state.to_dict()
    assert turn_card.apply_checklist_update(
        state, {"steps": ["a", "b"], "done": [1, 3]}, 2.0) is not None
    assert state.to_dict() == before


def test_done_and_failed_take_lists_and_the_note_goes_to_one_step():
    state = _three()
    assert turn_card.apply_checklist_update(
        state, {"done": [1], "failed": [2, 3], "start": 1, "note": "no answer"}, 1.0) is None
    assert [i.status for i in state.items] == ["done", "failed", "failed"]
    assert [i.note for i in state.items] == ["", "no answer", ""]
    assert [i.detail for i in state.items] == ["", "", ""]
    state = _three()
    turn_card.apply_checklist_update(state, {"done": 1, "start": 2, "note": "n"}, 1.0)
    assert (state.items[0].note, state.items[1].detail) == ("n", "")
    for bad in ([], [0], [True], "1", [1, "2"]):
        assert turn_card.validate_checklist_update({"done": bad}) is not None


def test_a_checklist_holds_at_most_40_steps():
    state = turn_card.TurnCardState(turn_id="t", items=[
        turn_card.ChecklistItem(f"s{i}") for i in range(39)])
    assert turn_card.apply_checklist_update(state, {"add": "fortieth"}, 1.0) is None
    assert turn_card.apply_checklist_update(state, {"add": "one too many"}, 1.0) is not None
    assert len(state.items) == 40


TABLE = [
    ("Read", {"file_path": "/srv/app/notes/plan.md"}, "Reading plan.md"),
    ("NotebookRead", {"notebook_path": "/srv/app/sums.ipynb"}, "Reading sums.ipynb"),
    ("Write", {"file_path": "/srv/app/main.py"}, "Changing main.py"),
    ("Edit", {"file_path": "/srv/app/main.py", "old_string": "a"}, "Changing main.py"),
    ("MultiEdit", {"file_path": "C:\\app\\main.py"}, "Changing main.py"),
    ("NotebookEdit", {"notebook_path": "/srv/app/sums.ipynb"}, "Changing sums.ipynb"),
    ("Bash", {"command": "rm -rf build", "description": "Clear the build folder"},
     "Clear the build folder"),
    ("Bash", {"command": "npm test"}, "Running a command"),
    ("Grep", {"pattern": "TODO"}, "Searching the files"),
    ("Glob", {"pattern": "**/*.py"}, "Searching the files"),
    ("LS", {"path": "/srv"}, "Searching the files"),
    ("WebSearch", {"query": "tomato leaf curl"}, "Searching the web for “tomato leaf curl”"),
    ("WebFetch", {"url": "https://user:pw@example.com:8443/a?b=c"}, "Reading example.com"),
    ("Task", {"description": "audit"}, "Handing a part to a helper"),
    ("Agent", {"prompt": "audit"}, "Handing a part to a helper"),
    ("TodoWrite", {"todos": []}, None),
    ("checklist", {"done": 1}, None),
    ("mcp__karakos-tools__checklist", {"done": 1}, None),
    ("mcp__home-hub__list_devices", {"x": "y"}, "Using list devices"),
    ("ToolSearch", {"query": "x"}, "Using ToolSearch"),
]


@pytest.mark.parametrize("name,args,expected", TABLE)
def test_plain_words_for_every_row(name, args, expected):
    assert turn_card.plain_step(name, args) == expected


def test_plain_words_are_at_most_60_characters():
    for name, args in (("Read", {"file_path": "/a/" + "n" * 200}),
                       ("WebSearch", {"query": "q " * 100}),
                       ("Bash", {"description": "d " * 100}),
                       ("mcp__s__" + "tool_" * 40, {})):
        text = turn_card.plain_step(name, args)
        assert len(text) <= 60, text
    assert turn_card.plain_step("WebSearch", {"query": "q " * 100}).endswith("…”")
