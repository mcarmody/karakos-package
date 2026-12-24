"""Components V2 card builders (core/lib/discord_card.py).

Run: python3 -m pytest -q core/tests/test_discord_card.py
"""
import os
import sys
from pathlib import Path

CORE = Path(os.path.abspath(__file__)).parents[1]
sys.path.insert(0, str(CORE / "lib"))

import discord_card as dc  # noqa: E402


def test_container_adds_accent_only_when_given():
    assert dc.container([dc.text("x")], 0xF9E2AF) == {
        "type": 17, "components": [{"type": 10, "content": "x"}], "accent_color": 0xF9E2AF}
    assert "accent_color" not in dc.container([], None)


def test_header_without_a_thumbnail_is_one_text_display():
    assert dc.header("### Title", None, None) == {"type": 10, "content": "### Title"}
    assert dc.header("### Title", "-# sub", None) == {"type": 10, "content": "### Title\n-# sub"}


def test_header_with_a_thumbnail_is_a_section_with_the_image_on_the_right():
    h = dc.header("### Title", "-# sub", "https://cdn.example/a.png")
    assert h == {"type": 9,
                 "components": [{"type": 10, "content": "### Title"}, {"type": 10, "content": "-# sub"}],
                 "accessory": {"type": 11, "media": {"url": "https://cdn.example/a.png"}}}
    only_title = dc.header("### Title", None, "https://cdn.example/a.png")
    assert only_title["components"] == [{"type": 10, "content": "### Title"}]


def test_card_payload_sets_v2_flags_and_no_content_or_embeds():
    body = dc.card_payload(dc.container([dc.text("x")], None))
    assert body["flags"] == 32768 == dc.IS_COMPONENTS_V2
    assert body["components"][0]["type"] == 17
    assert "content" not in body and "embeds" not in body
    assert body["allowed_mentions"] == {"parse": []}


def test_divider_is_a_small_separator():
    assert dc.divider() == {"type": 14, "divider": True, "spacing": 1}


def test_card_text_walks_nested_sections_and_joins_text_in_order():
    card = dc.container([
        dc.header("### Title", "-# sub", "https://cdn.example/a.png"),
        dc.divider(),
        dc.text("first row"),
        dc.container([dc.text("nested"), dc.divider()], None),
    ], None)
    assert dc.card_text(card) == "### Title\n-# sub\nfirst row\nnested"


def test_embed_to_card_maps_title_description_fields_and_footer_in_order():
    embed = {"title": "Working on it", "description": "one\ntwo", "color": 0x5865F2,
             "fields": [{"name": "Who", "value": "Amos"}, {"name": "When", "value": "now"}],
             "footer": {"text": "0 of 2 done"}}
    card = dc.embed_to_card(embed)
    assert card["accent_color"] == 0x5865F2 and card["type"] == 17
    assert card["components"] == [
        {"type": 10, "content": "### Working on it"},
        {"type": 10, "content": "one\ntwo"},
        {"type": 10, "content": "**Who**\nAmos"},
        {"type": 10, "content": "**When**\nnow"},
        {"type": 14, "divider": True, "spacing": 1},
        {"type": 10, "content": "-# 0 of 2 done"},
    ]


def test_embed_to_card_skips_missing_parts():
    card = dc.embed_to_card({"description": "only this", "color": 1})
    assert card["components"] == [{"type": 10, "content": "only this"}]


def test_append_build_sections_with_no_lines_returns_the_card_unchanged():
    card = dc.container([dc.text("### Steps")], 0xF9E2AF)
    assert dc.append_build_sections(card, []) is card


def test_append_build_sections_adds_one_divider_and_one_text_for_one_line():
    card = dc.container([dc.text("### Steps"), dc.text("☐ a")], 0xF9E2AF)
    out = dc.append_build_sections(card, ["🔨 Fix x · running"])
    assert out == {"type": 17, "accent_color": 0xF9E2AF, "components": [
        {"type": 10, "content": "### Steps"}, {"type": 10, "content": "☐ a"},
        {"type": 14, "divider": True, "spacing": 1}, {"type": 10, "content": "🔨 Fix x · running"}]}


def test_append_build_sections_joins_two_lines_under_one_text_display():
    card = dc.container([dc.text("### Steps")], None)
    out = dc.append_build_sections(card, ["⏳ One · queued", "✅ Two · done"])
    assert out["components"][-2] == {"type": 14, "divider": True, "spacing": 1}
    assert out["components"][-1] == {"type": 10, "content": "⏳ One · queued\n✅ Two · done"}
    assert "accent_color" not in out and out["type"] == 17


def test_append_build_sections_never_mutates_the_input():
    card = dc.container([dc.text("### Steps")], 1)
    before = repr(card)
    components = card["components"]
    out = dc.append_build_sections(card, ["x"])
    assert repr(card) == before and card["components"] is components and len(components) == 1
    assert out is not card and out["components"] is not components
