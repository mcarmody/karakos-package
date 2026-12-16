"""Fenced `embed` blocks in replies (lib/discord_embeds.py, RADAGAST-A).

The pure cases need nothing but the module. The last group drives the reply
path of bin/agent-server.py with a recording stub for Discord's REST calls. No network.
"""
import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))
import discord_embeds as de  # noqa: E402

PACKAGE_ROOT = Path(__file__).parent.parent
AGENT_SERVER = PACKAGE_ROOT / "bin" / "agent-server.py"
CHANNEL = "555000555"


def block(obj):
    return "```embed\n" + json.dumps(obj) + "\n```"


# -- extraction ---------------------------------------------------------------

def test_one_object_becomes_one_embed_and_no_content():
    content, embeds = de.extract_embed_blocks(block({"title": "Build 42", "color": 3066993}))
    assert content == ""
    assert embeds == [{"title": "Build 42", "color": 3066993}]


def test_array_becomes_several_embeds():
    text = block([{"title": "a"}, {"description": "b"}])
    content, embeds = de.extract_embed_blocks(text)
    assert content == ""
    assert [e.get("title") or e.get("description") for e in embeds] == ["a", "b"]


def test_block_mixed_with_prose_splits_content_and_embeds():
    text = "Status below.\n\n" + block({"title": "Deploy", "fields": [
        {"name": "Env", "value": "stage", "inline": True}]}) + "\n\nTell me if it looks wrong."
    content, embeds = de.extract_embed_blocks(text)
    assert content == "Status below.\n\nTell me if it looks wrong."
    assert embeds == [{"title": "Deploy",
                       "fields": [{"name": "Env", "value": "stage", "inline": True}]}]


@pytest.mark.parametrize("text", [
    "```embed\n{not json}\n```",                       # bad JSON: whole reply stays text
    "```embed\n{}\n```",                               # empty object
    "```embed\n{\"unknown\": 1}\n```",                 # no supported field
    "```embed\n[]\n```",                               # empty array
    "```embed\n\"just a string\"\n```",
    "```python\nprint('hi')\n```",                      # not an embed block
])
def test_unusable_reply_stays_plain_text(text):
    assert de.extract_embed_blocks(text) == (text, [])


def test_plain_reply_is_untouched():
    text = "No blocks here, just `code` and ```\nfence\n```"
    assert de.extract_embed_blocks(text) == (text, [])


def test_split_reply_disabled_leaves_text_alone():
    text = "hello\n" + block({"title": "x"})
    assert de.split_reply(text, enabled=False) == (text, [])
    assert de.split_reply(text, enabled=True) == ("hello", [{"title": "x"}])


# -- clip limits: each value at the limit is kept, one over is cut -------------

def test_title_clipped_to_256():
    assert de.clip_embed({"title": "t" * 256})["title"] == "t" * 256
    assert len(de.clip_embed({"title": "t" * 257})["title"]) == 256


def test_description_clipped_to_4096():
    assert len(de.clip_embed({"description": "d" * 4097})["description"]) == 4096


def test_fields_capped_at_25():
    fields = [{"name": "n", "value": "v"}] * 26
    assert len(de.clip_embed({"fields": fields})["fields"]) == 25


def test_field_name_clipped_to_256_and_value_to_1024():
    f = de.clip_embed({"fields": [{"name": "n" * 257, "value": "v" * 1025}]})["fields"][0]
    assert (len(f["name"]), len(f["value"])) == (256, 1024)
    f = de.clip_embed({"fields": [{"name": "n" * 256, "value": "v" * 1024}]})["fields"][0]
    assert (len(f["name"]), len(f["value"])) == (256, 1024)


def test_footer_text_clipped_to_2048():
    assert len(de.clip_embed({"footer": {"text": "f" * 2049}})["footer"]["text"]) == 2048
    assert len(de.clip_embed({"footer": {"text": "f" * 2048}})["footer"]["text"]) == 2048


def test_message_total_capped_at_6000_characters():
    big = {"title": "t" * 256, "description": "d" * 4096,
           "fields": [{"name": "n" * 256, "value": "v" * 1024}] * 25}
    _, embeds = de.extract_embed_blocks(block([big, big, big]))
    total = sum(len(e.get("title", "")) + len(e.get("description", ""))
                + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))
                + len((e.get("footer") or {}).get("text", "")) for e in embeds)
    assert total == 6000


def test_message_total_at_limit_is_kept_whole_and_one_over_is_cut():
    # Two descriptions of 4096 each are 8192; the message keeps 6000 of them.
    _, embeds = de.extract_embed_blocks(block([{"description": "d" * 4096},
                                               {"description": "d" * 1904}]))
    assert [len(e["description"]) for e in embeds] == [4096, 1904]
    _, embeds = de.extract_embed_blocks(block([{"description": "d" * 4096},
                                               {"description": "d" * 1905}]))
    assert [len(e["description"]) for e in embeds] == [4096, 1904]


def test_ten_embed_cap_per_message():
    _, embeds = de.extract_embed_blocks(block([{"title": str(i)} for i in range(11)]))
    assert [e["title"] for e in embeds] == [str(i) for i in range(10)]


def test_ten_cap_counts_across_blocks():
    text = "\n".join(block([{"title": f"a{i}"} for i in range(6)]) for _ in range(2))
    _, embeds = de.extract_embed_blocks(text)
    assert len(embeds) == 10


# -- field shape ----------------------------------------------------------------

def test_footer_string_converts_to_text_object():
    assert de.clip_embed({"title": "x", "footer": "built on stage"})["footer"] == {
        "text": "built on stage"}


def test_unknown_keys_drop():
    out = de.clip_embed({"title": "x", "provider": {"name": "a"}, "video": {"url": "https://example.com/v"},
                         "color": 1, "bogus": True})
    assert set(out) == {"title", "color"}


def test_color_must_be_an_int_in_range():
    assert "color" not in de.clip_embed({"title": "x", "color": "#ff0000"})
    assert "color" not in de.clip_embed({"title": "x", "color": True})
    assert "color" not in de.clip_embed({"title": "x", "color": 0x1000000})
    assert de.clip_embed({"title": "x", "color": 0xFFFFFF})["color"] == 0xFFFFFF


def test_bad_timestamp_and_url_drop_but_good_ones_keep():
    out = de.clip_embed({"title": "x", "timestamp": "yesterday", "url": "javascript:alert(1)"})
    assert out == {"title": "x"}
    out = de.clip_embed({"title": "x", "timestamp": "2026-11-03T12:00:00Z",
                         "url": "https://example.com/r"})
    assert out["timestamp"] == "2026-11-03T12:00:00Z" and out["url"] == "https://example.com/r"


def test_field_missing_name_or_value_is_dropped():
    out = de.clip_embed({"fields": [{"name": "a"}, {"value": "b"}, {"name": "c", "value": "d"}]})
    assert out["fields"] == [{"name": "c", "value": "d"}]


# -- author, image, thumbnail ------------------------------------------------------

def test_image_and_thumbnail_as_object_or_bare_string():
    out = de.clip_embed({"title": "x", "image": {"url": "https://example.com/a.png"},
                         "thumbnail": "https://example.com/t.png"})
    assert out["image"] == {"url": "https://example.com/a.png"}
    assert out["thumbnail"] == {"url": "https://example.com/t.png"}


def test_non_http_image_and_thumbnail_dropped():
    out = de.clip_embed({"title": "x", "image": "javascript:alert(1)",
                         "thumbnail": {"url": "ftp://example.com/t.png"}})
    assert out == {"title": "x"}


def test_attachment_image_survives_clip():
    out = de.clip_embed({"title": "x", "image": {"url": "attachment://visual-0.png"}})
    assert out["image"] == {"url": "attachment://visual-0.png"}


def test_attachment_thumbnail_survives_clip():
    out = de.clip_embed({"title": "x", "thumbnail": "attachment://visual-0.png"})
    assert out["thumbnail"] == {"url": "attachment://visual-0.png"}


def test_attachment_name_with_space_or_path_dropped():
    out = de.clip_embed({"title": "x", "image": "attachment://a b.png",
                         "thumbnail": {"url": "attachment://../x"}})
    assert out == {"title": "x"}


def test_file_scheme_still_dropped_and_attachment_refused_in_footer_icon():
    out = de.clip_embed({"title": "x", "image": "file:///etc/passwd",
                         "footer": {"text": "f", "icon_url": "attachment://x.png"}})
    assert out == {"title": "x", "footer": {"text": "f"}}


def test_author_as_object_or_string_with_http_links_only():
    out = de.clip_embed({"title": "x", "author": {"name": "Build bot",
                                                  "url": "https://example.com/bot",
                                                  "icon_url": "javascript:alert(1)"}})
    assert out["author"] == {"name": "Build bot", "url": "https://example.com/bot"}
    assert de.clip_embed({"title": "x", "author": "Build bot"})["author"] == {"name": "Build bot"}


def test_author_name_clipped_to_256_and_blank_author_dropped():
    assert len(de.clip_embed({"author": {"name": "a" * 300}})["author"]["name"]) == de.AUTHOR_NAME_MAX == 256
    assert "author" not in de.clip_embed({"title": "x", "author": {"name": "   "}})
    assert "author" not in de.clip_embed({"title": "x", "author": {"url": "https://example.com"}})


def test_image_only_embed_is_accepted():
    content, embeds = de.extract_embed_blocks(block({"image": {"url": "https://example.com/a.png"}}))
    assert content == ""
    assert embeds == [{"image": {"url": "https://example.com/a.png"}}]


def test_author_name_counts_toward_the_6000_total():
    # The author name (256) comes before the description: 256 + 4096 + 1648 = 6000.
    _, embeds = de.extract_embed_blocks(block([
        {"author": {"name": "a" * 256}, "description": "d" * 4096},
        {"description": "d" * 4096}]))
    assert [len(e.get("description", "")) for e in embeds] == [4096, 1648]
    assert len(embeds[0]["author"]["name"]) == 256


# -- malformed blocks stay in the text ----------------------------------------------

def test_malformed_block_stays_in_text_and_valid_block_becomes_embed(caplog):
    malformed = "```embed\n[oops\n```"
    text = "Before.\n" + malformed + "\n" + block({"title": "ok"}) + "\nAfter."
    with caplog.at_level("WARNING", logger="discord_embeds"):
        content, embeds = de.extract_embed_blocks(text)
    assert embeds == [{"title": "ok"}]
    assert content == "Before.\n" + malformed + "\n\nAfter."
    assert any("malformed embed block left in text" in r.getMessage() for r in caplog.records)


def test_block_with_non_object_item_is_malformed():
    bad = block([{"title": "a"}, "b"])
    content, embeds = de.extract_embed_blocks("x\n" + bad + "\n" + block({"title": "ok"}))
    assert content == "x\n" + bad
    assert embeds == [{"title": "ok"}]


# -- <gif> tags ------------------------------------------------------------------

@pytest.fixture
def no_gif_library(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_GIFS_PATH", str(tmp_path / "absent.json"))


def test_direct_gif_url_becomes_image_embed(no_gif_library):
    content, embeds = de.extract_embed_blocks("Look <gif>https://example.com/cat.gif</gif>")
    assert content == "Look"
    assert embeds == [{"image": {"url": "https://example.com/cat.gif"}}]


@pytest.mark.parametrize("url", [
    "https://example.com/cat.mp4",
    "https://example.com/cat.webm",
    "http://example.com/cat.gif",                  # not https
    "https://example.com/cat",                     # no gif extension, not a gif host
])
def test_refused_gif_url_stays_in_text(no_gif_library, url):
    text = f"Look <gif>{url}</gif> <gif>https://example.com/ok.gif</gif>"
    assert de.extract_embed_blocks(text) == (f"Look <gif>{url}</gif>",
                                             [{"image": {"url": "https://example.com/ok.gif"}}])


def test_giphy_page_url_resolves_to_media_url(no_gif_library):
    _, embeds = de.extract_embed_blocks("<gif>https://giphy.com/gifs/funny-cat-abc123XYZ</gif>")
    assert embeds == [{"image": {"url": "https://media.giphy.com/media/abc123XYZ/giphy.gif"}}]


def test_gif_library_key_via_env_path(tmp_path, monkeypatch):
    lib = tmp_path / "gifs.json"
    lib.write_text(json.dumps({"gifs": {"wave": "https://example.com/wave.webp"}}), encoding="utf-8")
    monkeypatch.setenv("KARAKOS_GIFS_PATH", str(lib))
    content, embeds = de.extract_embed_blocks("Hi <gif>wave</gif>")
    assert content == "Hi"
    assert embeds == [{"image": {"url": "https://example.com/wave.webp"}}]


def test_unknown_gif_key_stays_in_text_and_warns(no_gif_library, caplog):
    text = "Hi <gif>nope</gif>"
    with caplog.at_level("WARNING", logger="discord_embeds"):
        assert de.extract_embed_blocks(text) == (text, [])
    assert any("unresolved gif tag" in r.getMessage() for r in caplog.records)


def test_bad_gif_library_is_empty(tmp_path, monkeypatch):
    lib = tmp_path / "gifs.json"
    lib.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("KARAKOS_GIFS_PATH", str(lib))
    text = "<gif>wave</gif> <gif>https://example.com/ok.gif</gif>"
    assert de.extract_embed_blocks(text) == ("<gif>wave</gif>",
                                             [{"image": {"url": "https://example.com/ok.gif"}}])


def test_gif_tag_in_code_span_or_fence_is_left_alone(no_gif_library):
    real = "<gif>https://example.com/real.gif</gif>"
    span = "<gif>https://example.com/a.gif</gif>"
    content, embeds = de.extract_embed_blocks(f"Use `{span}` for gifs. {real}")
    assert content == f"Use `{span}` for gifs."
    assert embeds == [{"image": {"url": "https://example.com/real.gif"}}]
    content, embeds = de.extract_embed_blocks(f"Example:\n```\n{span}\n```\n{real}")
    assert content == f"Example:\n```\n{span}\n```"
    assert embeds == [{"image": {"url": "https://example.com/real.gif"}}]


def test_gif_without_any_embed_block_still_works(no_gif_library):
    content, embeds = de.extract_embed_blocks("Here.\n\n<gif>https://example.com/a.gif</gif>\n")
    assert content == "Here."
    assert embeds == [{"image": {"url": "https://example.com/a.gif"}}]


def test_gif_embeds_follow_block_embeds_in_text_order(no_gif_library):
    text = ("<gif>https://example.com/first.gif</gif>\n" + block({"title": "Status"})
            + "\n<gif>https://example.com/second.gif</gif>")
    content, embeds = de.extract_embed_blocks(text)
    assert content == ""
    assert embeds == [{"title": "Status"},
                      {"image": {"url": "https://example.com/first.gif"}},
                      {"image": {"url": "https://example.com/second.gif"}}]


# -- public aliases ---------------------------------------------------------------------

def test_extract_embeds_and_normalize_embeds_aliases():
    assert de.extract_embeds is de.extract_embed_blocks
    assert de.normalize_embeds({"title": "a"}) == [{"title": "a"}]
    assert de.normalize_embeds([{"title": str(i)} for i in range(12)])[-1] == {"title": "9"}
    assert len(de.normalize_embeds([{"title": str(i)} for i in range(12)])) == de.EMBEDS_MAX
    assert de.normalize_embeds([{"unknown": 1}, {}]) == []


# -- agent-server reply path -------------------------------------------------------

class Resp:
    def __init__(self, status, data):
        self.status, self._data = status, data

    async def json(self):
        return self._data

    async def text(self):
        return json.dumps(self._data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class MsgRest:
    """Records every channel-messages body."""

    def __init__(self):
        self.bodies = []

    def post(self, url, **kw):
        if str(url).endswith("/messages"):
            body = kw.get("json")
            if body is None:
                body = {"_form": True}
            self.bodies.append(body)
        return Resp(200, {"id": f"d-{len(self.bodies)}"})


@pytest.fixture
def ags(tmp_path, monkeypatch):
    pytest.importorskip("aiohttp")
    for d in ("logs", "data/health/agents"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    spec = importlib.util.spec_from_file_location("ags_embeds_under_test", AGENT_SERVER)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ags_embeds_under_test"] = module
    spec.loader.exec_module(module)
    module.agent_config = {"amos": {"model": "sonnet"}}
    module.AGENT_TOKENS = {"amos": "bot-token-amos"}
    module.POST_RETRY_BASE_SEC = 0.0
    module.OUTBOX_PATH = tmp_path / "data" / "outbox" / "outbox.db"
    return module


def reply_setup(ags, channel_ux=None):
    ags.channels_config = {"channels": {"general": {"id": CHANNEL, "ux": channel_ux or {}}}}
    ags.http_session = MsgRest()
    return ags.http_session


def test_embed_only_reply_posts_embeds_without_content(ags):
    rest = reply_setup(ags)
    asyncio.run(ags.post_to_discord("amos", CHANNEL, block({"title": "Status", "fields": [
        {"name": "Tests", "value": "pass"}]}), dead_letter=True))
    assert len(rest.bodies) == 1
    body = rest.bodies[0]
    assert "content" not in body
    assert body["embeds"] == [{"title": "Status", "fields": [{"name": "Tests", "value": "pass"}]}]


def test_gif_only_reply_posts_image_embed_without_content(ags, tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_GIFS_PATH", str(tmp_path / "absent.json"))
    rest = reply_setup(ags)
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "<gif>https://example.com/a.gif</gif>",
                                    dead_letter=True))
    assert len(rest.bodies) == 1
    assert "content" not in rest.bodies[0]
    assert rest.bodies[0]["embeds"] == [{"image": {"url": "https://example.com/a.gif"}}]


def test_attachment_image_block_still_posts_as_embed(ags):
    rest = reply_setup(ags)
    asyncio.run(ags.post_to_discord("amos", CHANNEL, block({"title": "Chart", "image": {
        "url": "attachment://visual-0.png"}}), dead_letter=True))
    assert len(rest.bodies) == 1
    assert "content" not in rest.bodies[0]
    assert rest.bodies[0]["embeds"] == [{"title": "Chart",
                                         "image": {"url": "attachment://visual-0.png"}}]


def test_mixed_reply_posts_prose_as_content_with_embeds(ags):
    rest = reply_setup(ags)
    text = "Deploy finished.\n" + block({"title": "stage", "color": 3066993})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, text, dead_letter=True))
    assert rest.bodies[0]["content"] == "Deploy finished."
    assert rest.bodies[0]["embeds"] == [{"title": "stage", "color": 3066993}]


def test_plain_text_reply_has_no_embeds_key(ags):
    rest = reply_setup(ags)
    asyncio.run(ags.post_to_discord("amos", CHANNEL, "```embed\n{bad\n```", dead_letter=True))
    assert rest.bodies[0]["content"] == "```embed\n{bad\n```"
    assert "embeds" not in rest.bodies[0]


def test_suppress_embeds_on_posts_text_untouched(ags):
    rest = reply_setup(ags, channel_ux={"suppress_embeds": True})
    text = "Status\n" + block({"title": "stage"})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, text, dead_letter=True))
    assert rest.bodies[0]["content"] == text
    assert "embeds" not in rest.bodies[0] and rest.bodies[0]["flags"] == 4


def test_embeds_switch_off_posts_text_untouched(ags):
    rest = reply_setup(ags, channel_ux={"embeds": False})
    text = "Status\n" + block({"title": "stage"})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, text, dead_letter=True))
    assert rest.bodies[0]["content"] == text and "embeds" not in rest.bodies[0]


def test_direct_path_never_extracts(ags):
    rest = reply_setup(ags)
    text = "tool line\n" + block({"title": "x"})
    asyncio.run(ags.post_to_discord("amos", CHANNEL, text))
    assert rest.bodies[0]["content"] == text and "embeds" not in rest.bodies[0]


def test_inline_gif_leaves_single_space():
    text, embeds = de.extract_embed_blocks("well <gif>https://e.com/a.gif</gif> done")
    assert text == "well done"
    assert embeds == [{"image": {"url": "https://e.com/a.gif"}}]
