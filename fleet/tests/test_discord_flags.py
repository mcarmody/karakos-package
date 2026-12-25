"""Tests for lib/discord_flags.py — the shared SUPPRESS_EMBEDS helper.

Link previews are never wanted: every Karakos poster must OR
SUPPRESS_EMBEDS (4) into its payload's `flags` on message create and edit —
but ONLY when the payload carries no non-empty `embeds` array. Discord's
API reference defines the flag as "do not include any embeds when
serializing this message": it hides every embed on the message, including
a caller-built rich embed, not just Discord's own auto-unfurl. A payload
with embeds must come back with `flags` untouched.
"""
import os
import pathlib
import sys

HERE = pathlib.Path(os.path.abspath(__file__)).parent
WORKSPACE = HERE.parent
sys.path.insert(0, str(WORKSPACE))

from lib.discord_flags import SUPPRESS_EMBEDS, with_suppress_embeds  # noqa: E402


def test_suppress_embeds_value_is_bit_2():
    assert SUPPRESS_EMBEDS == 4


def test_sets_flags_on_payload_with_no_existing_flags():
    payload = {"content": "hello"}
    out = with_suppress_embeds(payload)
    assert out["flags"] == 4
    assert out["content"] == "hello"


def test_ors_into_existing_flags_without_clobbering():
    # SUPPRESS_NOTIFICATIONS = 4096, a real flag other posters set.
    payload = {"content": "hi", "flags": 4096}
    out = with_suppress_embeds(payload)
    assert out["flags"] == 4096 | 4
    assert out["flags"] & 4096  # original bit preserved
    assert out["flags"] & 4     # new bit present


def test_idempotent_when_called_twice():
    payload = {"content": "hi"}
    with_suppress_embeds(payload)
    with_suppress_embeds(payload)
    assert payload["flags"] == 4


def test_leaves_flags_untouched_when_payload_has_embeds():
    embed = {"title": "a rich embed we built on purpose"}
    payload = {"embeds": [embed]}
    out = with_suppress_embeds(payload)
    assert out["embeds"] == [embed]
    assert "flags" not in out


def test_preserves_existing_flags_when_payload_has_embeds():
    embed = {"title": "a rich embed we built on purpose"}
    payload = {"embeds": [embed], "flags": 4096}
    out = with_suppress_embeds(payload)
    assert out["embeds"] == [embed]
    assert out["flags"] == 4096


def test_sets_flag_when_embeds_array_is_empty():
    # An empty `embeds` list carries no rich embed to hide, so this is the
    # same as no embeds at all.
    payload = {"content": "hi", "embeds": []}
    out = with_suppress_embeds(payload)
    assert out["flags"] == 4


def test_mutates_and_returns_same_dict():
    payload = {"content": "hi"}
    out = with_suppress_embeds(payload)
    assert out is payload
