"""Fenced `embed` blocks and `<gif>` tags in agent replies become Discord embeds. Stdlib only; the gif library is read at call time.

An agent reply may contain a fenced block tagged `embed`. The block holds one
embed object, or a JSON array of them:

    ```embed
    {"title": "Build 42", "color": 3066993, "fields": [{"name": "Tests", "value": "pass", "inline": true}]}
    ```

Text outside the blocks is the message content. Only the first 10 objects
count (`EMBEDS_MAX`); the rest are dropped. A block that is not valid JSON, whose
items are not all objects, or whose object has no supported field left after
clipping is malformed: it stays in the content text unchanged, the other valid
blocks in the same reply still become embeds, and a warning is logged. Supported
fields: title, description, color (int), fields[{name, value, inline}], footer
(object with text, or a string), author (object with name, url and icon_url, or
a string), image and thumbnail (object with url, or a string URL), timestamp
(ISO 8601) and url (http or https). Unknown keys are dropped.

image and thumbnail also accept `attachment://<name>`, a file attached to the
message, where name is letters, digits, `.`, `_` or `-`. Every other link field
(author url and icon_url, url) takes http or https only.

A `<gif>REF</gif>` tag is one more image embed, appended after the block embeds
in text order. REF is a direct https URL to a `.gif` or `.webp`, an https URL on
a giphy or tenor media host, a `giphy.com/gifs/<slug>-<id>` page URL, or a key in
the gif library: a JSON file `{"gifs": {"key": "https://..."}}` at the path in
`KARAKOS_GIFS_PATH`, else `config/gifs.json` under the workspace root. A missing
or unreadable library is empty. An unresolved tag stays in the text. A tag inside
a code span or a fence is an example and is left alone.
"""
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import sys as _sys
_sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".")))
from paths import workspace_root  # noqa: E402

log = logging.getLogger(__name__)

# Discord limits (per embed unless noted).
TITLE_MAX = 256
DESCRIPTION_MAX = 4096
FIELDS_MAX = 25
FIELD_NAME_MAX = 256
FIELD_VALUE_MAX = 1024
FOOTER_MAX = 2048
AUTHOR_NAME_MAX = 256
TOTAL_MAX = 6000          # characters across all embeds of one message
EMBEDS_MAX = 10           # embeds per message

# An opening fence at the start of a line, a body, and a closing fence line.
BLOCK_RE = re.compile(r"^[ \t]{0,3}```[ \t]*embed[ \t]*\r?\n(.*?)^[ \t]{0,3}```[ \t]*$",
                      re.M | re.S)
# Any fence (an unterminated one runs to the end of the text), or an inline code span.
CODE_RE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
GIF_RE = re.compile(r"<gif>\s*(.*?)\s*</gif>", re.I | re.S)
GIF_EXTENSIONS = (".gif", ".webp")
GIF_REFUSED_EXTENSIONS = (".mp4", ".webm")
GIF_HOST_RE = re.compile(r"^(media[0-9]*\.giphy\.com|media[0-9]*\.tenor\.com|i\.giphy\.com)$")
GIPHY_PAGE_HOSTS = ("giphy.com", "www.giphy.com")
GIPHY_PAGE_RE = re.compile(r"^/gifs/(?:[^/]*-)?([A-Za-z0-9]+)/?$")
ATTACHMENT_RE = re.compile(r"attachment://[A-Za-z0-9._-]+")


def _text(value: Any, limit: int) -> str:
    """`value` clipped to `limit` characters, or "" when it is not a string or is blank."""
    if not isinstance(value, str):
        return ""
    cut = value[:limit]
    return cut if cut.strip() else ""


def _fields(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in value:
        if len(out) >= FIELDS_MAX:
            break
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"), FIELD_NAME_MAX)
        val = _text(item.get("value"), FIELD_VALUE_MAX)
        if not (name and val):
            continue
        field: Dict[str, Any] = {"name": name, "value": val}
        if isinstance(item.get("inline"), bool):
            field["inline"] = item["inline"]
        out.append(field)
    return out


def _footer(value: Any) -> Optional[Dict[str, str]]:
    raw = value.get("text") if isinstance(value, dict) else value
    text = _text(raw, FOOTER_MAX)
    return {"text": text} if text else None


def _author(value: Any) -> Optional[Dict[str, str]]:
    if isinstance(value, str):
        value = {"name": value}
    if not isinstance(value, dict):
        return None
    name = _text(value.get("name"), AUTHOR_NAME_MAX)
    if not name:
        return None
    out: Dict[str, str] = {"name": name}
    for key in ("url", "icon_url"):
        if _http_url(value.get(key)):
            out[key] = value[key]
    return out


def _image(value: Any) -> Optional[Dict[str, str]]:
    url = value.get("url") if isinstance(value, dict) else value
    return {"url": url} if _http_url(url) or _attachment_url(url) else None


def _attachment_url(value: Any) -> bool:
    return isinstance(value, str) and ATTACHMENT_RE.fullmatch(value) is not None


def _iso8601(value: str) -> bool:
    try:
        datetime.fromisoformat(value[:-1] + "+00:00" if value[-1:] in ("Z", "z") else value)
    except ValueError:
        return False
    return True


def _split(value: str):
    try:
        return urlsplit(value)
    except ValueError:
        return None


def _http_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    parts = _split(value)
    return parts is not None and parts.scheme in ("http", "https") and bool(parts.netloc)


def clip_embed(embed: Any) -> Dict[str, Any]:
    """One embed object cut to Discord's limits, with unknown keys dropped.

    Returns {} when nothing supported is left; callers treat that as "not an embed".
    """
    if not isinstance(embed, dict):
        return {}
    out: Dict[str, Any] = {}
    title = _text(embed.get("title"), TITLE_MAX)
    if title:
        out["title"] = title
    author = _author(embed.get("author"))
    if author:
        out["author"] = author
    description = _text(embed.get("description"), DESCRIPTION_MAX)
    if description:
        out["description"] = description
    color = embed.get("color")
    if isinstance(color, int) and not isinstance(color, bool) and 0 <= color <= 0xFFFFFF:
        out["color"] = color
    fields = _fields(embed.get("fields"))
    if fields:
        out["fields"] = fields
    footer = _footer(embed.get("footer"))
    if footer:
        out["footer"] = footer
    for key in ("image", "thumbnail"):
        image = _image(embed.get(key))
        if image:
            out[key] = image
    timestamp = embed.get("timestamp")
    if isinstance(timestamp, str) and timestamp and _iso8601(timestamp):
        out["timestamp"] = timestamp
    url = embed.get("url")
    if _http_url(url):
        out["url"] = url
    return out


def _budget(embed: Dict[str, Any], left: int) -> Tuple[Optional[Dict[str, Any]], int]:
    """`embed` cut to the `left` characters of the message total, and what remains.

    Counted text, in Discord's order: title, author name, description, field
    names and values, footer text. None when no embed part survives.
    """
    def take(s: str) -> str:
        nonlocal left
        kept = s[:left]
        left -= len(kept)
        return kept if kept.strip() else ""

    out: Dict[str, Any] = {}
    if "title" in embed:
        kept = take(embed["title"])
        if kept:
            out["title"] = kept
    if "author" in embed:
        name = take(embed["author"]["name"])
        if name:
            out["author"] = {**embed["author"], "name": name}
    if "description" in embed:
        kept = take(embed["description"])
        if kept:
            out["description"] = kept
    if "fields" in embed:
        fields = []
        for f in embed["fields"]:
            name = take(f["name"])
            value = take(f["value"]) if name else ""
            if name and value:
                fields.append({**f, "name": name, "value": value})
        if fields:
            out["fields"] = fields
    if "footer" in embed:
        kept = take(embed["footer"]["text"])
        if kept:
            out["footer"] = {"text": kept}
    for key in ("image", "thumbnail", "color", "timestamp", "url"):
        if key in embed:
            out[key] = embed[key]
    if not any(k in out for k in ("title", "description", "fields", "footer", "author",
                                  "image", "thumbnail")):
        return None, left
    return out, left


def _fit(clipped: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The clipped embeds that fit one message: the first EMBEDS_MAX, within TOTAL_MAX."""
    embeds: List[Dict[str, Any]] = []
    left = TOTAL_MAX
    for obj in clipped[:EMBEDS_MAX]:
        cut, left = _budget(obj, left)
        if cut is not None:
            embeds.append(cut)
    return embeds


def _parse_block(body: str) -> Optional[List[Dict[str, Any]]]:
    """The clipped embeds of one block, or None if the block is malformed."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    items = data if isinstance(data, list) else [data]
    if not items or not all(isinstance(i, dict) for i in items):
        return None
    clipped = [clip_embed(i) for i in items]
    if not all(clipped):
        return None
    return clipped


def _gif_url(ref: str) -> Optional[str]:
    """`ref` as a gif URL Discord can show, or None. Covers the URL forms, not the library."""
    parts = _split(ref)
    if parts is None or parts.scheme != "https" or not parts.netloc:
        return None
    path = parts.path.lower()
    if path.endswith(GIF_REFUSED_EXTENSIONS):
        return None
    host = (parts.hostname or "").lower()
    if path.endswith(GIF_EXTENSIONS) or GIF_HOST_RE.match(host):
        return ref
    if host in GIPHY_PAGE_HOSTS:
        page = GIPHY_PAGE_RE.match(parts.path)
        if page:
            return f"https://media.giphy.com/media/{page.group(1)}/giphy.gif"
    return None


def _gif_library() -> Dict[str, str]:
    """The `gifs` map of the library file. A missing or bad file is an empty library."""
    path = os.environ.get("KARAKOS_GIFS_PATH") or str(Path(workspace_root()) / "config" / "gifs.json")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    gifs = data.get("gifs") if isinstance(data, dict) else None
    if not isinstance(gifs, dict):
        return {}
    return {k: v for k, v in gifs.items() if isinstance(k, str) and isinstance(v, str)}


def _resolve_gif(ref: str) -> Optional[str]:
    ref = ref.strip()
    if not ref:
        return None
    url = _gif_url(ref)
    if url is None:
        library = _gif_library()
        if ref in library:
            url = _gif_url(library[ref])
    return url


def _overlaps(span: Tuple[int, int], spans: List[Tuple[int, int]]) -> bool:
    return any(start < span[1] and span[0] < end for start, end in spans)


def extract_embed_blocks(text: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """Split a reply into (content, embeds).

    `content` is the reply with the valid embed blocks and resolved gif tags
    removed, stripped; it is "" when the reply was only those. Malformed blocks
    and unresolved tags stay in it. With no embed at all the reply comes back
    unchanged as (text, []).
    """
    if not isinstance(text, str):
        return text, []
    if "```" not in text and "<gif>" not in text.lower():
        return text, []

    code = [m.span() for m in CODE_RE.finditer(text)]
    removed: List[Tuple[int, int]] = []
    objects: List[Dict[str, Any]] = []
    for m in BLOCK_RE.finditer(text):
        parsed = _parse_block(m.group(1))
        if parsed is None:
            log.warning("[discord_embeds] malformed embed block left in text: %s",
                        m.group(1)[:80].strip())
            continue
        removed.append(m.span())
        objects.extend(parsed)
    embeds = _fit(objects)

    for m in GIF_RE.finditer(text):
        if _overlaps(m.span(), code):
            continue
        if len(embeds) >= EMBEDS_MAX:
            log.warning("[discord_embeds] gif tag over the %d-embed limit left in text", EMBEDS_MAX)
            break
        url = _resolve_gif(m.group(1))
        if url is None:
            log.warning("[discord_embeds] unresolved gif tag left in text: %s", m.group(1)[:80])
            continue
        embeds.append({"image": {"url": url}})
        removed.append(m.span())

    if not embeds:
        return text, []

    pieces, last = [], 0
    for start, end in sorted(removed):
        piece = text[last:start]
        # An inline tag between two spaces would leave a double space behind.
        if piece.endswith(" ") and text[end:end + 1] == " ":
            piece = piece[:-1]
        pieces.append(piece)
        last = end
    pieces.append(text[last:])
    content = re.sub(r"\n{3,}", "\n\n", "".join(pieces)).strip()
    return content, embeds


extract_embeds = extract_embed_blocks


def normalize_embeds(value: Any) -> List[Dict[str, Any]]:
    """One embed object or a list of them, clipped. Empty ones are dropped; at most EMBEDS_MAX."""
    items = value if isinstance(value, list) else [value]
    clipped = [c for c in (clip_embed(i) for i in items) if c]
    return clipped[:EMBEDS_MAX]


def split_reply(text: Any, enabled: bool = True) -> Tuple[str, List[Dict[str, Any]]]:
    """`extract_embed_blocks` when `enabled`, else the text untouched with no embeds.

    `enabled` is False when the channel has `embeds` off or `suppress_embeds` on.
    """
    if not enabled:
        return text, []
    return extract_embed_blocks(text)
