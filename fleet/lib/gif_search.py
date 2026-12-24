"""GIF search: Giphy when a key is configured, else Tenor's public search page.

Tenor needs no key: https://tenor.com/search/<slug>-gifs returns HTML with
direct media URLs. The `AAAAM/` variant is the preview; `AAAAC/` is the 400px
version and is what we post (verified 2026-10-23).

Every function returns a list of dicts shaped
    {"url": <image to post>, "preview": <still or "">, "slug": <name>}
and never raises on network or HTTP errors (returns [] and logs a warning).
The Giphy key and Giphy request URL are never logged.
"""
import json
import logging
import os
import re
import urllib.parse
import urllib.request

log = logging.getLogger("gif_search")

GIPHY_KEY_PATH = "~/.karakos/secrets/giphy-api-key"
TENOR_MEDIA_RE = re.compile(r"https://media[0-9]*\.tenor\.com/[A-Za-z0-9_-]+AAAAM/[A-Za-z0-9_.-]+\.gif")


def _slug(query: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(query).lower()).strip("-")


def tenor_search(query: str, limit: int = 10, timeout: float = 10) -> list[dict]:
    slug = _slug(query)
    if not slug:
        return []
    req = urllib.request.Request(
        f"https://tenor.com/search/{slug}-gifs",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except Exception as ex:
        log.warning("tenor search failed for %r (%s)", slug, type(ex).__name__)
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for preview in TENOR_MEDIA_RE.findall(body):
        if preview in seen:
            continue
        seen.add(preview)
        out.append({
            "url": preview.replace("AAAAM/", "AAAAC/"),
            "preview": preview,
            "slug": preview.rsplit("/", 1)[1][: -len(".gif")],
        })
        if len(out) >= limit:
            break
    return out


def giphy_search(query: str, key: str, limit: int = 10, timeout: float = 10) -> list[dict]:
    qs = urllib.parse.urlencode({"api_key": key, "q": query, "limit": limit, "rating": "pg-13"})
    try:
        with urllib.request.urlopen(f"https://api.giphy.com/v1/gifs/search?{qs}", timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as ex:
        log.warning("giphy search failed (%s)", type(ex).__name__)
        return []
    data = payload.get("data") if isinstance(payload, dict) else None
    out: list[dict] = []
    for item in data or []:
        try:
            url = item["images"]["original"]["url"]
        except (TypeError, KeyError):
            continue
        if not url:
            continue
        try:
            preview = item["images"]["fixed_width_small_still"]["url"] or ""
        except (TypeError, KeyError):
            preview = ""
        out.append({"url": url, "preview": preview, "slug": (item.get("slug") if isinstance(item, dict) else "") or ""})
        if len(out) >= limit:
            break
    return out


def search(query: str, limit: int = 10) -> list[dict]:
    key = ""
    try:
        with open(os.path.expanduser(GIPHY_KEY_PATH), encoding="utf-8") as fh:
            key = fh.read().strip()
    except OSError:
        key = ""
    if key:
        results = giphy_search(query, key, limit=limit)
        if results:
            return results
    return tenor_search(query, limit=limit)
