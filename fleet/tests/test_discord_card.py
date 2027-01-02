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


def test_append_build_sections_renders_button_section_for_dict_with_url():
    card = dc.container([dc.text("### Steps")], 1)
    entry = {"line": "✅ Fix card `karakos` · *2m 10s*",
             "url": "https://github.com/mcarmody/karakos/pull/42", "label": "PR #42"}
    out = dc.append_build_sections(card, [entry])
    assert out["components"][-2] == {"type": 14, "divider": True, "spacing": 1}
    assert out["components"][-1] == {
        "type": 9,
        "components": [{"type": 10, "content": "✅ Fix card `karakos` · *2m 10s*"}],
        "accessory": {"type": 2, "style": 5, "label": "PR #42",
                      "url": "https://github.com/mcarmody/karakos/pull/42"},
    }
    assert "✅ Fix card `karakos` · *2m 10s*" in dc.card_text(out)


def test_append_build_sections_groups_consecutive_plain_lines_around_sections():
    card = dc.container([dc.text("### Steps")], 1)
    btn = {"line": "✅ Two", "url": "https://github.com/a/b/pull/2", "label": "PR #2"}
    no_url = {"line": "🕓 Four", "url": "", "label": "PR #4"}
    out = dc.append_build_sections(card, ["⏳ One", btn, "⛔ Three", no_url])
    tail = out["components"][1:]
    assert tail == [
        {"type": 14, "divider": True, "spacing": 1},
        {"type": 10, "content": "⏳ One"},
        {"type": 9, "components": [{"type": 10, "content": "✅ Two"}],
         "accessory": {"type": 2, "style": 5, "label": "PR #2", "url": "https://github.com/a/b/pull/2"}},
        {"type": 10, "content": "⛔ Three\n🕓 Four"},
    ]


def test_append_build_sections_falls_back_to_link_text_past_40_components():
    # Container (1) + 12 sections with thumbnail accessories (12 * 3 = 36) = 37 components.
    # Adding divider (1) -> 38. A section (3) would be 41 > 40, so it falls back to text (39).
    children = [dc.header("### H", None, "https://cdn.example/a.png") for _ in range(12)]
    card = dc.container(children, 1)
    assert dc._count_components(card) == 37
    btn = {"line": "✅ Big", "url": "https://github.com/a/b/pull/9", "label": "PR #9"}
    out = dc.append_build_sections(card, [btn])
    assert out["components"][-1] == {"type": 10, "content": "✅ Big [PR #9](https://github.com/a/b/pull/9)"}
    assert dc._count_components(out) == 39


def test_append_build_sections_allows_section_that_hits_40_exactly():
    # Container (1) + 11 sections (33) + 2 text displays (2) = 36. Divider (1) -> 37.
    # First section (3) -> 40 (allowed). Second button (3) -> 43 (falls back to text).
    children = [dc.header("### H", None, "https://cdn.example/a.png") for _ in range(11)]
    children += [dc.text("a"), dc.text("b")]
    card = dc.container(children, 1)
    assert dc._count_components(card) == 36
    b1 = {"line": "✅ One", "url": "https://github.com/a/b/pull/1", "label": "PR #1"}
    b2 = {"line": "✅ Two", "url": "https://github.com/a/b/pull/2", "label": "PR #2"}
    out = dc.append_build_sections(card, [b1, b2])
    assert out["components"][-2]["type"] == 9
    assert out["components"][-1] == {"type": 10, "content": "✅ Two [PR #2](https://github.com/a/b/pull/2)"}
