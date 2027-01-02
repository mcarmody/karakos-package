"""Discord Components V2 card builders.

A V2 message carries its layout as components, not `content` or `embeds`: Discord rejects a
payload that has either next to IS_COMPONENTS_V2. card_payload() is the only place that sets
the flag, so a caller cannot send a half-V2 body by accident.

Component types used here: 2 button, 9 section, 10 text display, 11 thumbnail, 14 separator, 17 container.
"""
from __future__ import annotations

IS_COMPONENTS_V2 = 1 << 15  # 32768
MAX_COMPONENTS = 40

_BUTTON = 2
_BUTTON_LINK = 5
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


def _count_components(node: dict) -> int:
    """Total components in a V2 tree, counted recursively including section accessories."""
    total = 1
    for child in node.get("components") or []:
        if isinstance(child, dict):
            total += _count_components(child)
    accessory = node.get("accessory")
    if isinstance(accessory, dict):
        total += _count_components(accessory)
    return total


def append_build_sections(checklist_card: dict, build_lines: list[str | dict]) -> dict:
    """The checklist card with a build status section under its steps: one divider, then the
    build entries. Each entry is a string or a dict {line, url, label}. A dict with url and label
    becomes a section (type 9) with a link button accessory (cost 3); if adding it would exceed
    MAX_COMPONENTS (40), it falls back to a plain line ending ` [label](url)`. Consecutive plain
    lines share one text display. Empty build_lines returns the card itself. Never mutates the
    input or its components list: the result is a shallow copy with a new components list."""
    if not build_lines:
        return checklist_card
    added: list[dict] = [divider()]
    count = _count_components(checklist_card) + 1
    pending: list[str] = []

    def flush() -> None:
        nonlocal count
        if pending:
            added.append(text("\n".join(pending)))
            count += 1
            pending.clear()

    for entry in build_lines:
        if isinstance(entry, dict) and isinstance(entry.get("line"), str):
            line = entry["line"]
            url = entry.get("url")
            label = entry.get("label")
            has_button = isinstance(url, str) and bool(url) and isinstance(label, str) and bool(label)
        else:
            line = entry
            url = label = None
            has_button = False
        if has_button:
            section_cost = 3 + (1 if pending else 0)
            if count + section_cost <= MAX_COMPONENTS:
                flush()
                added.append({
                    "type": _SECTION,
                    "components": [text(line)],
                    "accessory": {"type": _BUTTON, "style": _BUTTON_LINK, "label": label, "url": url},
                })
                count += 3
            else:
                pending.append(f"{line} [{label}]({url})")
        else:
            pending.append(line)
    flush()
    out = dict(checklist_card)
    out["components"] = list(checklist_card.get("components") or []) + added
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
