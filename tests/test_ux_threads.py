"""Link-preview suppression (step 6.2), and `ux.threads`, which is still
accepted and opens nothing. A recording stub for Discord's REST calls."""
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


@pytest.fixture
def ags(tmp_path):
    for d in ("logs", "data/health/agents"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    prev = os.environ.get("WORKSPACE_ROOT")
    os.environ["WORKSPACE_ROOT"] = str(tmp_path)
    try:
        spec = importlib.util.spec_from_file_location("ags_ux_threads_under_test", AGENT_SERVER)
        module = importlib.util.module_from_spec(spec)
        sys.modules["ags_ux_threads_under_test"] = module
        spec.loader.exec_module(module)
    finally:
        if prev is None:
            os.environ.pop("WORKSPACE_ROOT", None)
        else:
            os.environ["WORKSPACE_ROOT"] = prev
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
        return self._lines.pop(0) if self._lines else b""


class FakeProc:
    def __init__(self, stdout):
        self.stdin, self.stdout, self.pid = FakeStdin(), stdout, 4242


def stream(n):
    lines = [json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": f"step {i}"}}]}}).encode() + b"\n"
        for i in range(n)]
    lines.append(json.dumps({"type": "result", "session_id": "s", "result": "done",
                             "usage": {"input_tokens": 1, "output_tokens": 1}}).encode() + b"\n")
    return lines


class Resp:
    def __init__(self, status, payload=None):
        self.status, self._p = status, payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._p

    async def text(self):
        return ""


class FakeRest:
    def __init__(self):
        self.calls = []

    def post(self, url, **kw):
        self.calls.append((url, kw.get("json")))
        return Resp(201, {"id": "T-1"})


def test_threads_key_is_accepted_and_opens_no_thread(ags):
    ags.channels_config = {"channels": {"general": {
        "id": CHANNEL, "ux": {"threads": {"after_s": 0}}}}}
    cards = []

    async def fake_card_post(agent, cid, payload):
        cards.append(cid)
        return "card-1", 200, None

    async def fake_card_edit(agent, cid, mid, payload):
        return 200, None

    ags.post_discord_card = fake_card_post
    ags.edit_discord_card = fake_card_edit
    ags.http_session = rest = FakeRest()
    ags.agent_processes["amos"] = FakeProc(FakeStdout(stream(14)))
    asyncio.run(ags.read_agent_response("amos", CHANNEL, ["m1"]))
    assert cards == [CHANNEL] and rest.calls == []
    assert ags.ux_config().for_channel("general").threads is not None


# -- suppress embeds ---------------------------------------------------------------

class MsgRest:
    """Records every channel-messages body; thread creation is not used here."""

    def __init__(self):
        self.bodies = []

    def post(self, url, **kw):
        if str(url).endswith("/messages"):
            self.bodies.append(kw.get("json"))
        return Resp(200, {"id": f"d-{len(self.bodies)}"})


def suppress_setup(ags, tmp_path, top=None, channel_ux=None):
    ags.POST_RETRY_BASE_SEC = 0.0
    ags.OUTBOX_PATH = tmp_path / "data" / "outbox" / "outbox.db"
    ags.channels_config = {"channels": {"general": {"id": CHANNEL, "ux": channel_ux or {}}},
                           **({"ux": top} if top is not None else {})}
    ags.http_session = MsgRest()
    return ags.http_session


@pytest.mark.parametrize("dead_letter", [False, True])
def test_suppress_embeds_flag_on_text_posts(ags, tmp_path, dead_letter):
    rest = suppress_setup(ags, tmp_path, channel_ux={"suppress_embeds": True})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "see https://example.com/x",
                                    dead_letter=dead_letter))
    assert [b["flags"] for b in rest.bodies] == [4]


@pytest.mark.parametrize("dead_letter", [False, True])
def test_no_flag_when_off(ags, tmp_path, dead_letter):
    rest = suppress_setup(ags, tmp_path)
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "see https://example.com/x",
                                    dead_letter=dead_letter))
    assert len(rest.bodies) == 1 and "flags" not in rest.bodies[0]


def test_install_wide_switch_and_channel_override(ags, tmp_path):
    rest = suppress_setup(ags, tmp_path, top={"suppress_embeds": True})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "a"))
    ags.channels_config["channels"]["general"]["ux"] = {"suppress_embeds": False}
    ags._ux_parsed["cfg"] = None
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "b"))
    assert ["flags" in b for b in rest.bodies] == [True, False]


def test_payload_posts_never_carry_it(ags, tmp_path):
    rest = suppress_setup(ags, tmp_path, channel_ux={"suppress_embeds": True})
    asyncio.run(ags.post_discord_payload("amos", CHANNEL, {"content": "ask", "embeds": [{"title": "q"}]}))
    assert len(rest.bodies) == 1 and "flags" not in rest.bodies[0]


def test_registered_thread_inherits_parent_setting(ags, tmp_path):
    rest = suppress_setup(ags, tmp_path, channel_ux={"suppress_embeds": True})
    ags.ux_threads["T-9"] = CHANNEL
    asyncio.run(ags.post_to_discord("amos", "T-9", "in the thread"))
    asyncio.run(ags.post_to_discord("amos", "8888", "elsewhere"))
    assert [b.get("flags") for b in rest.bodies] == [4, None]
