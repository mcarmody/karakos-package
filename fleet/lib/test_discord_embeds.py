"""Tests for lib/discord_embeds.py. Run: python3 -m pytest lib/test_discord_embeds.py"""
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(os.path.abspath(__file__)).parent))
import discord_embeds as de  # noqa: E402


def blk(obj):
    return "```embed\n" + (obj if isinstance(obj, str) else json.dumps(obj)) + "\n```"


def test_single_block_stripped():
    text = "Hello\n" + blk({"title": "T", "description": "D", "color": 5}) + "\nBye"
    clean, embeds = de.extract_embeds(text)
    assert "embed" not in clean and "Hello" in clean and "Bye" in clean
    assert embeds == [{"title": "T", "description": "D", "color": 5}]


def test_list_and_multiple_blocks():
    text = blk([{"title": "a"}, {"title": "b"}]) + "\nmid\n" + blk({"title": "c"})
    clean, embeds = de.extract_embeds(text)
    assert clean == "mid"
    assert [e["title"] for e in embeds] == ["a", "b", "c"]


def test_embed_only_gives_empty_content():
    clean, embeds = de.extract_embeds(blk({"title": "x"}))
    assert clean == "" and len(embeds) == 1


def test_clipping():
    e = {"title": "t" * 400, "description": "d" * 5000,
         "fields": [{"name": "n" * 300, "value": "v" * 2000, "inline": True}] * 30}
    out = de.normalize_embeds(e)[0]
    assert len(out["title"]) == 256
    assert len(out["fields"]) <= 25
    assert all(len(f["name"]) <= 256 and len(f["value"]) <= 1024 for f in out["fields"])
    assert de._total(out) <= 6000


def test_max_ten_and_combined_cap():
    assert len(de.normalize_embeds([{"title": str(i)} for i in range(15)])) == 10
    big = [{"description": "x" * 4000}, {"description": "y" * 4000}]
    assert len(de.normalize_embeds(big)) == 1


def test_malformed_json_left_in_text():
    text = "before\n" + blk("{not json") + "\nafter"
    clean, embeds = de.extract_embeds(text)
    assert clean == text and embeds == []


def test_malformed_block_kept_valid_block_stripped():
    text = blk("{bad") + "\n" + blk({"title": "ok"})
    clean, embeds = de.extract_embeds(text)
    assert "{bad" in clean and "ok" not in clean
    assert len(embeds) == 1


def test_non_embed_fence_untouched():
    text = "```json\n{\"title\": \"x\"}\n```"
    assert de.extract_embeds(text) == (text, [])


# --- <gif> reply tag -------------------------------------------------------

GIF_URL = "https://media.giphy.com/media/abc123/giphy.gif"


def _no_library(monkeypatch, tmp_path):
    monkeypatch.setattr(de, "GIFS_PATH", tmp_path / "gifs.json")


def test_gif_direct_url_tag_becomes_image_embed(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    clean, embeds = de.extract_embeds("Look <gif>https://example.com/cat.GIF?x=1</gif> ok")
    assert "<gif>" not in clean and "example.com" not in clean
    assert clean == "Look  ok"
    assert embeds == [{"image": {"url": "https://example.com/cat.GIF?x=1"}}]


def test_gif_tag_removed_and_text_kept(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    clean, embeds = de.extract_embeds("Before\n<gif>" + GIF_URL + "</gif>\nAfter")
    assert clean == "Before\n\nAfter"
    assert embeds == [{"image": {"url": GIF_URL}}]


def test_gif_giphy_page_url_to_media_url(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    assert de.resolve_gif("https://giphy.com/gifs/cat-dance-party-xT9IgG50Fb7Mi0prBC") == \
        "https://media.giphy.com/media/xT9IgG50Fb7Mi0prBC/giphy.gif"
    assert de.resolve_gif("https://giphy.com/gifs/xT9IgG50Fb7Mi0prBC") is None
    assert de.resolve_gif("https://giphy.com/stickers/cat-abc123") is None


def test_gif_media_hosts_accepted(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    for url in ("https://media3.giphy.com/media/x/giphy", "https://i.giphy.com/abc.webp",
                "https://media.tenor.com/abc/cat.gif"):
        assert de.resolve_gif(url) == url
    for url in ("https://media.tenor.com/abc/cat.mp4", "https://x.example/a.webm"):
        assert de.resolve_gif(url) is None


def test_gif_library_name_resolves(monkeypatch, tmp_path):
    lib = tmp_path / "gifs.json"
    lib.write_text(json.dumps({"gifs": {"shrug": "https://media.tenor.com/shrug/shrug.gif"}}))
    monkeypatch.setattr(de, "GIFS_PATH", lib)
    clean, embeds = de.extract_embeds("<gif>shrug</gif>")
    assert clean == ""
    assert embeds == [{"image": {"url": "https://media.tenor.com/shrug/shrug.gif"}}]


def test_gif_library_missing_or_bad_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(de, "GIFS_PATH", tmp_path / "nope.json")
    assert de.resolve_gif("shrug") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    monkeypatch.setattr(de, "GIFS_PATH", bad)
    assert de.resolve_gif("shrug") is None


def test_gif_unknown_ref_left_in_text(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    text = "hi <gif>nosuchgif</gif> there"
    assert de.extract_embeds(text) == (text, [])


def test_gif_http_url_left_in_text(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    text = "<gif>http://example.com/cat.gif</gif>"
    assert de.extract_embeds(text) == (text, [])


def test_gif_tag_case_insensitive_and_multiline(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    clean, embeds = de.extract_embeds("<GIF>\n  " + GIF_URL + "\n</Gif>")
    assert clean == "" and embeds == [{"image": {"url": GIF_URL}}]


def test_embed_block_then_gif_both_in_order(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    text = "<gif>" + GIF_URL + "</gif>\n" + blk({"title": "T"})
    clean, embeds = de.extract_embeds(text)
    assert clean == ""
    assert embeds == [{"title": "T"}, {"image": {"url": GIF_URL}}]


def test_gif_respects_max_embeds(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    text = blk([{"title": f"t{i}"} for i in range(9)]) + "\n<gif>" + GIF_URL + "</gif> <gif>" + GIF_URL + "</gif>"
    clean, embeds = de.extract_embeds(text)
    assert len(embeds) == 10
    assert embeds[-1] == {"image": {"url": GIF_URL}}
    assert clean.count("<gif>") == 1


def test_no_gif_tag_no_change(monkeypatch, tmp_path):
    _no_library(monkeypatch, tmp_path)
    assert de.extract_embeds("plain text") == ("plain text", [])


def test_gif_tag_inside_code_is_left_alone(monkeypatch, tmp_path):
    lib = tmp_path / "gifs.json"
    lib.write_text(json.dumps({"gifs": {"woohoo": "https://media.example/w.gif"}}))
    monkeypatch.setattr(de, "GIFS_PATH", lib)
    text = "ends with `<gif>woohoo</gif>` and\n```\n<gif>woohoo</gif>\n```\nreal: <gif>woohoo</gif>"
    clean, embeds = de.extract_embeds(text)
    assert embeds == [{"image": {"url": "https://media.example/w.gif"}}]
    assert clean.count("<gif>woohoo</gif>") == 2
