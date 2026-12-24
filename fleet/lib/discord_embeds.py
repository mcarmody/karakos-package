"""Shared Discord rich-embed helper.

Rich embeds are available to every agent, so replies can use Discord formatting.

An agent's text reply may carry one or more fenced blocks tagged `embed`
holding JSON (one Discord embed object, or a list of up to 10):

    ```embed
    {"title": "Deploy", "description": "ok", "color": 5763719,
     "fields": [{"name": "host", "value": "pi", "inline": true}]}
    ```

`extract_embeds(text)` strips those blocks from the text and returns
`(clean_text, embeds)` with every embed validated and clipped to Discord's
limits. A block whose JSON is malformed (or is not an object/list of
objects) is left in the text untouched and a warning is logged: content is
never dropped.

GIF tag: a reply may carry `<gif>REF</gif>`,
where REF is a direct media URL (https, path ending .gif/.webp (video .mp4/.webm is refused), or a
media*.giphy.com / media*.tenor.com / i.giphy.com host), a giphy.com/gifs/...
page URL, or a key in data/gifs.json (the house library). `extract_embeds`
removes each resolved tag and appends an image embed after any ```embed
blocks, in text order, within MAX_EMBEDS. An unresolved tag stays in the text
and logs a warning, so nothing is silently dropped.

Pair with lib/discord_flags.with_suppress_embeds, which already skips
SUPPRESS_EMBEDS when `embeds` is non-empty.
"""
import json
import logging
import os
import re
import sys
import urllib.parse
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

log = logging.getLogger(__name__)

MAX_EMBEDS = 10
MAX_TOTAL = 6000
LIMITS = {"title": 256, "description": 4096}
FIELD_NAME = 256
FIELD_VALUE = 1024
MAX_FIELDS = 25
FOOTER_TEXT = 2048
AUTHOR_NAME = 256

EMBED_BLOCK_RE = re.compile(r"```embed[ \t]*\r?\n(.*?)```[ \t]*(?:\r?\n|$)", re.DOTALL)
GIF_TAG_RE = re.compile(r"<gif>\s*(.*?)\s*</gif>", re.IGNORECASE | re.DOTALL)
GIFS_PATH = _paths.data() / "gifs.json"
_DIRECT_EXT = (".gif", ".webp")
_VIDEO_EXT = (".mp4", ".webm")  # Discord image embeds do not play video
_MEDIA_HOST_RE = re.compile(r"(media\d*\.giphy\.com|media\d*\.tenor\.com|i\.giphy\.com)", re.IGNORECASE)
_GIPHY_ID_RE = re.compile(r"[A-Za-z0-9]+")
_CODE_SPAN_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


def _clip(s, n):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[: max(n - 1, 0)] + "…"


def _total(e):
    t = len(e.get("title", "")) + len(e.get("description", ""))
    for f in e.get("fields", []):
        t += len(f["name"]) + len(f["value"])
    t += len(e.get("footer", {}).get("text", ""))
    t += len(e.get("author", {}).get("name", ""))
    return t


def clip_embed(raw):
    """Validate/clip one embed dict. Returns a clean dict, or None if it ends
    up with nothing renderable."""
    if not isinstance(raw, dict):
        return None
    e = {}
    for k in ("title", "description"):
        if raw.get(k) not in (None, ""):
            e[k] = _clip(raw[k], LIMITS[k])
    for k in ("url", "timestamp"):
        if isinstance(raw.get(k), str) and raw[k]:
            e[k] = raw[k]
    if isinstance(raw.get("color"), int) and not isinstance(raw["color"], bool):
        e["color"] = max(0, min(raw["color"], 0xFFFFFF))
    fields = []
    raw_fields = raw.get("fields") if isinstance(raw.get("fields"), list) else []
    for f in raw_fields[:MAX_FIELDS]:
        if not isinstance(f, dict):
            continue
        name, value = _clip(f.get("name"), FIELD_NAME), _clip(f.get("value"), FIELD_VALUE)
        if not name.strip() or not value.strip():
            continue
        fld = {"name": name, "value": value}
        if f.get("inline"):
            fld["inline"] = True
        fields.append(fld)
    if fields:
        e["fields"] = fields
    ft = raw.get("footer")
    if isinstance(ft, dict) and ft.get("text"):
        e["footer"] = {"text": _clip(ft["text"], FOOTER_TEXT)}
    au = raw.get("author")
    if isinstance(au, dict) and au.get("name"):
        e["author"] = {"name": _clip(au["name"], AUTHOR_NAME)}
    for k in ("image", "thumbnail"):
        v = raw.get(k)
        if isinstance(v, dict) and isinstance(v.get("url"), str):
            e[k] = {"url": v["url"]}
    # 6000-char total per embed: shed trailing fields, then trim description.
    while _total(e) > MAX_TOTAL and e.get("fields"):
        e["fields"].pop()
    if _total(e) > MAX_TOTAL and "description" in e:
        over = _total(e) - MAX_TOTAL
        e["description"] = _clip(e["description"], max(len(e["description"]) - over, 1))
    if not e.get("fields"):
        e.pop("fields", None)
    renderable = ("title", "description", "fields", "image", "thumbnail", "author", "footer")
    return e if any(k in e for k in renderable) else None


def normalize_embeds(obj):
    """dict | list[dict] -> clipped list (max 10, 6000 chars combined)."""
    items = obj if isinstance(obj, list) else [obj]
    out, running = [], 0
    for it in items:
        e = clip_embed(it)
        if e is None:
            continue
        t = _total(e)
        if running + t > MAX_TOTAL:
            break  # Discord caps the whole message at 6000 across embeds
        running += t
        out.append(e)
        if len(out) >= MAX_EMBEDS:
            break
    return out


def _load_gifs():
    """House library: the `gifs` object of data/gifs.json. Missing or bad file = empty."""
    try:
        with open(GIFS_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    gifs = data.get("gifs") if isinstance(data, dict) else None
    return gifs if isinstance(gifs, dict) else {}


def resolve_gif(ref):
    """`<gif>` reference -> direct media URL, or None if it cannot be resolved."""
    if not ref:
        return None
    ref = str(ref).strip()
    if ref.startswith("https://"):
        parts = urllib.parse.urlsplit(ref)
        host = (parts.hostname or "").lower()
        if parts.path.lower().endswith(_VIDEO_EXT):
            return None
        if parts.path.lower().endswith(_DIRECT_EXT) or _MEDIA_HOST_RE.fullmatch(host):
            return ref
        if host in ("giphy.com", "www.giphy.com"):
            segs = [s for s in parts.path.split("/") if s]
            if len(segs) == 2 and segs[0] == "gifs" and "-" in segs[1]:
                gif_id = segs[1].rsplit("-", 1)[1]
                if _GIPHY_ID_RE.fullmatch(gif_id):
                    return f"https://media.giphy.com/media/{gif_id}/giphy.gif"
            return None
    url = _load_gifs().get(ref)
    return url if isinstance(url, str) and url else None


def extract_embeds(text):
    """Return (text_without_valid_embed_blocks_and_resolved_gif_tags, embeds).
    Malformed ```embed blocks and unresolved <gif> tags stay in the text and log
    a warning."""
    if not text or ("```embed" not in text and not GIF_TAG_RE.search(text)):
        return text, []
    embeds = []
    clean = text

    if "```embed" in text:
        def _sub(m):
            try:
                data = json.loads(m.group(1))
                if not isinstance(data, (dict, list)):
                    raise ValueError("embed JSON must be an object or list")
                parsed = normalize_embeds(data)
                if not parsed:
                    raise ValueError("embed has no renderable content")
            except Exception as ex:
                log.warning("[discord_embeds] malformed embed block left in text: %s", ex)
                return m.group(0)
            embeds.extend(parsed)
            return ""

        clean = EMBED_BLOCK_RE.sub(_sub, clean)

    def _gif(m):
        if len(embeds) >= MAX_EMBEDS:
            return m.group(0)
        url = resolve_gif(m.group(1))
        if not url:
            log.warning("[discord_embeds] unresolved <gif> tag left in text: %r", m.group(1)[:200])
            return m.group(0)
        embeds.append({"image": {"url": url}})
        return ""

    # A tag shown as code (`<gif>x</gif>` or inside a ``` fence) is an example, not a post.
    code_spans = [m.span() for m in _CODE_SPAN_RE.finditer(clean)]

    def _gif_outside_code(m):
        if any(a <= m.start() < b for a, b in code_spans):
            return m.group(0)
        return _gif(m)

    clean = GIF_TAG_RE.sub(_gif_outside_code, clean)
    if not embeds:
        return text, []
    embeds = normalize_embeds(embeds)  # global caps across all blocks
    return clean.strip(), embeds
