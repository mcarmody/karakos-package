"""Discord Components V2 card builders.

A V2 message carries its layout as components, not `content` or `embeds`: Discord rejects a
payload that has either next to IS_COMPONENTS_V2. card_payload() is the only place that sets
the flag, so a caller cannot send a half-V2 body by accident.

Component types used here: 9 section, 10 text display, 11 thumbnail, 14 separator, 17 container.
"""
from __future__ import annotations

IS_COMPONENTS_V2 = 1 << 15  # 32768

_TEXT = 10
_SECTION = 9
_THUMBNAIL = 11
_SEPARATOR = 14
_CONTAINER = 17


def text(content: str) -> dict:
    return {"type": _TEXT, "content": content}


def divider() -> dict:
    return {"type": _SEPARATOR, "divider": True, "spacing": 1}


def container(children: list, accent: int | None) -> dict:
    card: dict = {"type": _CONTAINER, "components": children}
    if accent is not None:
        card["accent_color"] = accent
    return card


def header(title_md: str, subtitle_md: str | None, thumb_url: str | None) -> dict:
    """The title (and subtitle) block. With a thumbnail it is a section whose accessory is the
    image on the right; without one it is a single text display."""
    if thumb_url is None:
        return text(title_md + ("\n" + subtitle_md if subtitle_md else ""))
    parts = [text(title_md)] + ([text(subtitle_md)] if subtitle_md else [])
    return {"type": _SECTION, "components": parts,
            "accessory": {"type": _THUMBNAIL, "media": {"url": thumb_url}}}


def append_build_sections(checklist_card: dict, build_lines: list[str]) -> dict:
    """The checklist card with a build status section under its steps: one divider, then the
    build lines as one text display. Empty build_lines returns the card itself. Never mutates the
    input or its components list: the result is a shallow copy with a new components list."""
    if not build_lines:
        return checklist_card
    out = dict(checklist_card)
    out["components"] = list(checklist_card.get("components") or []) + [
        divider(), text("\n".join(build_lines))]
    return out


def card_payload(card: dict) -> dict:
    return {"components": [card], "flags": IS_COMPONENTS_V2, "allowed_mentions": {"parse": []}}


def card_text(card: dict) -> str:
    """Every text display's content in the tree, in order, one per line. For gate_post/audit_post."""
    out: list[str] = []

    def walk(node: dict) -> None:
        if node.get("type") == _TEXT and isinstance(node.get("content"), str):
            out.append(node["content"])
        for child in node.get("components", []) or []:
            walk(child)

    walk(card)
    return "\n".join(out)


def embed_to_card(embed: dict) -> dict:
    """Any embed dict as a V2 container: accent from its colour, then title, description, fields,
    and footer in that order."""
    children: list = []
    if embed.get("title"):
        children.append(header("### " + embed["title"], None, None))
    if embed.get("description"):
        children.append(text(embed["description"]))
    for field in embed.get("fields") or []:
        children.append(text("**" + field["name"] + "**\n" + field["value"]))
    footer = (embed.get("footer") or {}).get("text")
    if footer:
        children.append(divider())
        children.append(text("-# " + footer))
    return container(children, embed.get("color"))
