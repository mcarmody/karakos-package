"""
Tests for #91 (tool-call activity half): a four-minute turn is
indistinguishable from a hung one.

A turn says what it is doing on one Discord card (lib/turn_card.py), and the
dashboard gets one line for each call (`describe_tool_call`). These tests are
about three things: the dashboard line says which tool AND on what, the card
fires by default, and a turn making fifty tool calls does not post fifty
messages.
"""

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
AGENT_SERVER = PACKAGE_ROOT / "bin" / "agent-server.py"

pytest.importorskip("aiohttp")

CHANNEL = "555000555"


def _load(name, path, workspace):
    prev = os.environ.get("WORKSPACE_ROOT")
    os.environ["WORKSPACE_ROOT"] = str(workspace)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    finally:
        if prev is None:
            os.environ.pop("WORKSPACE_ROOT", None)
        else:
            os.environ["WORKSPACE_ROOT"] = prev
    return module


@pytest.fixture
def ags(tmp_path):
    for d in ("logs", "data/health/agents"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    module = _load("ags_tool_lines_under_test", AGENT_SERVER, tmp_path)
    module.agent_config = {"amos": {"model": "sonnet"}}
    module.AGENT_TOKENS = {"amos": "bot-token-amos"}
    return module


class FakeStdin:
    def write(self, data):
        pass

    async def drain(self):
        return None


class FakeStdout:
    def __init__(self, lines):
        self._lines = list(lines)

    async def readline(self):
        await asyncio.sleep(0)      # like a pipe: the card worker gets a turn
        return self._lines.pop(0) if self._lines else b""


class FakeProc:
    def __init__(self, stdout):
        self.stdin = FakeStdin()
        self.stdout = stdout
        self.pid = 4242


def assistant_event(*tool_calls):
    """A stream-json assistant event carrying tool_use blocks."""
    return json.dumps({
        "type": "assistant",
        "message": {"content": [
            {"type": "tool_use", "name": name, "input": tool_input}
            for name, tool_input in tool_calls
        ]},
    }).encode() + b"\n"


def result_event(text="done"):
    return json.dumps({
        "type": "result", "session_id": "s1", "result": text,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }).encode() + b"\n"


def drive(ags, lines, *, channel_id=CHANNEL, config=None):
    """Run one turn's stream through read_agent_response, capturing card posts."""
    posted = []

    async def fake_post(agent, cid, payload):
        posted.append({"channel_id": cid, "payload": payload})
        return f"card-{len(posted)}", 200, None

    async def fake_edit(agent, cid, mid, payload):
        return 200, None

    ags.post_discord_card = fake_post
    ags.edit_discord_card = fake_edit
    if config is not None:
        ags.agent_config = {"amos": config}
    ags.agent_processes["amos"] = FakeProc(FakeStdout(lines))
    asyncio.run(ags.read_agent_response("amos", channel_id, ["msg-1"]))
    return posted


# --------------------------------------------------------------------------
# The dashboard line
# --------------------------------------------------------------------------

@pytest.mark.parametrize("tool_name,tool_input,expected", [
    ("Bash", {"command": "npm test"}, "⚙ Bash — npm test"),
    ("Read", {"file_path": "/srv/app/main.py"}, "⚙ Read — /srv/app/main.py"),
    ("Grep", {"pattern": "TODO"}, "⚙ Grep — TODO"),
    ("WebFetch", {"url": "https://example.com"}, "⚙ WebFetch — https://example.com"),
    ("Task", {"description": "audit the config"}, "⚙ Task — audit the config"),
])
def test_summary_names_the_tool_and_what_it_is_working_on(ags, tool_name, tool_input, expected):
    assert ags.describe_tool_call(tool_name, tool_input) == expected


def test_edit_reports_its_path_not_its_patch_body(ags):
    """Key order is load-bearing: an Edit carries the whole replacement text,
    and the path is the part a human reads."""
    line = ags.describe_tool_call("Edit", {
        "file_path": "/srv/app/main.py",
        "old_string": "a" * 500,
        "new_string": "b" * 500,
    })
    assert line == "⚙ Edit — /srv/app/main.py"


def test_unknown_tool_degrades_to_the_bare_name(ags):
    """Tool inputs carry file contents, patch bodies and credentials, and
    this line goes to a Discord channel. An unrecognised tool gets its name
    and nothing else — never a dump of its arguments."""
    line = ags.describe_tool_call("mcp__vault__read", {
        "secret": "hunter2", "token": "ghp_realish", "body": "x" * 200,
    })
    assert line == "⚙ mcp__vault__read"
    assert "hunter2" not in line and "ghp_realish" not in line


def test_long_and_multiline_detail_is_flattened_and_truncated(ags):
    line = ags.describe_tool_call("Bash", {"command": "for i in 1 2 3; do\n  echo " + "x" * 200 + "\ndone"})
    assert "\n" not in line
    assert line.startswith("⚙ Bash — ")
    assert line.endswith("…")
    assert len(line) < 130


def test_backticks_cannot_break_out_of_the_line(ags):
    line = ags.describe_tool_call("Bash", {"command": "echo `whoami`"})
    assert "`" not in line


def test_missing_and_malformed_input_do_not_raise(ags):
    assert ags.describe_tool_call("Bash", None) == "⚙ Bash"
    assert ags.describe_tool_call("Bash", {}) == "⚙ Bash"
    assert ags.describe_tool_call("Bash", "not-a-dict") == "⚙ Bash"
    assert ags.describe_tool_call("Bash", {"command": "   "}) == "⚙ Bash"
    assert ags.describe_tool_call(None, {}) == "⚙ unknown"


# --------------------------------------------------------------------------
# Whether it fires at all
# --------------------------------------------------------------------------

def test_tool_lines_are_on_by_default(ags):
    """The whole defect. tool_streaming defaulted to False and nothing in
    this repo set it, so the branch was unreachable on every install."""
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()])
    assert len(posted) == 1
    assert "Running a command" in json.dumps(posted[0]["payload"], ensure_ascii=False)


def test_tool_lines_can_still_be_turned_off(ags):
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()],
                   config={"model": "sonnet", "tool_streaming": False})
    assert posted == []


def _listed(ags, ux):
    """Put CHANNEL in channels.json with a per-channel ux block."""
    ags.channels_config = {"channels": {"general": {"id": CHANNEL, "ux": ux}}}


def test_channel_override_false_silences_an_agent_that_streams(ags):
    _listed(ags, {"tool_streaming": False})
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()],
                   config={"model": "sonnet", "tool_streaming": True})
    assert posted == []


def test_channel_override_true_streams_for_an_agent_that_is_silent(ags):
    _listed(ags, {"tool_streaming": True})
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()],
                   config={"model": "sonnet", "tool_streaming": False})
    assert len(posted) == 1
    assert "Running a command" in json.dumps(posted[0]["payload"], ensure_ascii=False)


def test_unset_channel_override_inherits_the_agent_setting(ags):
    _listed(ags, {})
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()],
                   config={"model": "sonnet", "tool_streaming": False})
    assert posted == []


def test_silent_mode_posts_nothing(ags):
    """channel_id "0" is the local/headless lane — there is no channel to
    reassure."""
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()], channel_id="0")
    assert posted == []


def test_tool_lines_are_not_dead_lettered(ags):
    """Cards post directly via the Components V2 endpoint, never dead-lettered."""
    posted = drive(ags, [assistant_event(("Bash", {"command": "npm test"})),
                         result_event()])
    assert len(posted) == 1
    assert posted[0]["payload"]["flags"] == (1 << 15)


def test_lines_land_before_the_final_reply(ags):
    """The card is posted during the turn before the final reply."""
    posted = drive(ags, [
        assistant_event(("Bash", {"command": "npm test"})),
        result_event("all green"),
    ])
    assert len(posted) == 1
    assert "Running a command" in json.dumps(posted[0]["payload"], ensure_ascii=False)


# --------------------------------------------------------------------------
# Not becoming the thing it fixes
# --------------------------------------------------------------------------

def test_a_burst_of_tool_calls_does_not_post_one_message_each(ags):
    """A burst of tool calls creates ONE card message, not fifty."""
    burst = assistant_event(*[("Bash", {"command": "true", "description": f"Running step {i}"}) for i in range(50)])
    posted = drive(ags, [burst, result_event()])

    assert len(posted) == 1
    assert "Running step 49" in json.dumps(posted[0]["payload"], ensure_ascii=False)


def test_the_first_call_is_never_throttled(ags):
    """Liveness is the point: a turn whose first tool call is silent for
    five seconds is exactly the silence #91 is about."""
    ags.TOOL_EVENT_MIN_INTERVAL = 3600
    posted = drive(ags, [assistant_event(("Bash", {"command": "x", "description": "first"})),
                         result_event()])
    assert len(posted) == 1
    assert "first" in json.dumps(posted[0]["payload"], ensure_ascii=False)


def test_a_long_turn_posts_one_card_when_calls_are_spread_out(ags):
    """Even across 40 tool calls, only one card message is posted per turn."""
    ags.TOOL_EVENT_MIN_INTERVAL = 0
    events = [assistant_event(("Bash", {"command": f"step {i}"})) for i in range(40)]
    posted = drive(ags, events + [result_event()])
    assert len(posted) == 1


def test_the_throttle_resets_between_turns(ags):
    """Per-turn state, not global — otherwise the second turn of a busy day
    is silent, which is the bug again with extra steps."""
    ags.TOOL_EVENT_MIN_INTERVAL = 3600

    first = drive(ags, [assistant_event(("Bash", {"command": "x", "description": "turn one"})),
                        result_event()])
    second = drive(ags, [assistant_event(("Bash", {"command": "x", "description": "turn two"})),
                         result_event()])

    assert len(first) == 1 and "turn one" in json.dumps(first[0]["payload"])
    assert len(second) == 1 and "turn two" in json.dumps(second[0]["payload"])
