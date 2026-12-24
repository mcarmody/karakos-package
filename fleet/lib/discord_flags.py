"""Shared Discord message-flag helper.

Link previews are never wanted: every Karakos poster must suppress Discord's
auto-generated URL unfurl on both message create and message edit.

SUPPRESS_EMBEDS (Discord message flag bit 2, value 4) is defined by
Discord's API reference as "do not include any embeds when serializing
this message" — it hides EVERY embed on the message, including a
caller-supplied `embeds` array (a rich embed we build on purpose, e.g. a
status card or approval prompt), not just the auto-generated URL unfurl.
So this helper only sets the flag when the payload carries no non-empty
`embeds` array; a payload with rich embeds is returned unchanged so those
embeds keep rendering.

That also means the flag must never be added on an edit of a message that
already carries embeds, even if that particular PATCH body omits
`embeds` — the flag applies to the whole message as Discord re-serializes
it, not just to the fields present in the PATCH body. Callers editing an
embed message should not call this helper at all for that request.

Always OR this into any existing `flags` value already on the payload
(e.g. SUPPRESS_NOTIFICATIONS = 4096) — never overwrite it.

For discord.py send/edit calls, prefer the library's own
`suppress_embeds=True` kwarg instead of this helper; it does the same OR
internally, and must only be used on calls that pass no `embed=`/`embeds=`.
This helper is for the many Karakos posters that talk to the Discord REST
API directly (requests/aiohttp), where there is no library kwarg to reach
for.
"""

SUPPRESS_EMBEDS = 1 << 2  # 4


def with_suppress_embeds(payload: dict) -> dict:
    """OR SUPPRESS_EMBEDS into payload["flags"], unless the payload carries
    a non-empty `embeds` array — the flag suppresses ALL embeds on the
    message, not just Discord's auto-generated URL unfurl, so a payload
    with rich embeds is returned unchanged.

    Mutates and returns the same dict, so it composes inline:
        requests.post(url, json=with_suppress_embeds({"content": text}))

    Safe to call more than once — ORing SUPPRESS_EMBEDS into itself is a
    no-op.
    """
    if payload.get("embeds"):
        return payload
    payload["flags"] = payload.get("flags", 0) | SUPPRESS_EMBEDS
    return payload
