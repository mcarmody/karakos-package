#!/usr/bin/env python3
"""pdp_resolver.py — resolve real Product Detail Page URLs from retailer search.

The goal: stop a model guessing product
URLs, and stop paying a scraping API to avoid it. The engine choice rests on
load tests rather than taste:

  * A common approach renders through a self-hosted Browserless container on
    127.0.0.1:3000. We do not run one, there is no Docker on the desktop, and
    the Pi is the one host where a Chromium container must not live. So the
    renderer here is Playwright's Chromium, already installed on the desktop.
  * A direct-HTTP fallback cannot work as a real path. Retailers
    serve a bot wall to a plain urllib request, and a bot wall parses as zero
    products rather than as an error, so the fallback would quietly turn "we
    got blocked" into "nothing matched".

Every URL returned came out of that retailer's own search page, and --check
re-opens each one in the same browser to confirm it resolves. A pre-flight over
plain curl from the Pi would report perfectly good product URLs as dead.

  pdp_resolver.py "running shoes" --retailer zappos
  pdp_resolver.py "wireless headphones" --check --json
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

from bs4 import BeautifulSoup

# The root above skills/: follow directory links (.claude/skills), never the file's own link.
WORKSPACE = Path(os.path.realpath(os.path.dirname(os.path.abspath(__file__)))).parents[2]
RENDER = WORKSPACE / "bin" / "render-page.sh"

# Verified live 2026-09-01. `pdp` is matched against hrefs on the rendered
# search page; the pattern is what separates a product from the site's own
# navigation, which is most of what a retail page is made of.
RETAILERS = {
    "zappos": {
        "search": "https://www.zappos.com/search?term={q}",
        "base": "https://www.zappos.com",
        "pdp": r"^/p/[^\"]+/product/\d+",
        "wait": 5000,
    },
    "target": {
        "search": "https://www.target.com/s?searchTerm={q}",
        "base": "https://www.target.com",
        "pdp": r"^/p/[^\"]+/-/A-\d+",
        "wait": 8000,
    },
    "bestbuy": {
        "search": "https://www.bestbuy.com/site/searchpage.jsp?st={q}",
        "base": "https://www.bestbuy.com",
        "pdp": r"^/product/[^\"#]+",
        "wait": 10000,
    },
}

# Tried and rejected, all measured 2026-09-01 with the desktop browser. Listed
# so the next person does not spend the same twenty minutes rediscovering it —
# and because the pattern matters: general merchandise renders, hardware and
# marketplace giants do not.
BLOCKED = {
    "rei": "Akamai Access Denied, headless or not",
    "lowes": "Akamai Access Denied, headless or not",
    "homedepot": "serves an error page to a headless browser",
    "amazon": "2 KB shell, no results",
    "walmart": "renders but the results grid never populates",
    "acehardware": "renders but the results grid never populates",
}

# Consequence worth stating plainly: this skill has NO hardware or tool
# coverage. "Best cordless drill" resolves to search links at all three
# supported retailers because none of them sell drills, and every hardware
# retailer tried refuses a browser. Closing that gap needs a paid retail API
# such as SerpApi's Amazon engine, and that is a
# spending decision, not a coding one.


def render(url: str, wait_ms: int, mode: str = "html") -> str:
    r = subprocess.run(
        [str(RENDER), url, str(wait_ms)],
        capture_output=True, text=True, timeout=240,
        env={"RENDER_MODE": mode, "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"render failed ({r.returncode}): {r.stderr.strip()[:300]}")
    return r.stdout


def check(url: str) -> dict:
    """Pre-flight. Reports the redirect target too: retailers rewrite a search
    result href to a canonical PDP, and the canonical one is the link worth
    handing to a person."""
    try:
        d = json.loads(render(url, 1500, mode="status"))
        return {"ok": 200 <= d.get("status", 0) < 400, **d}
    except Exception as e:
        return {"ok": False, "status": 0, "error": str(e)[:200]}


# Words that carry no identity. Without this "wireless" alone can satisfy a
# match and any pair of headphones looks like the right pair of headphones.
NOISE = {
    "the", "and", "for", "with", "wireless", "bluetooth", "headphones",
    "earbuds", "noise", "cancelling", "canceling", "over", "ear", "black",
    "white", "inch", "model", "new", "best",
}


def _tokens(text: str):
    # Single digits are kept. A "9-Cup" model tokenises to 9/cup, and dropping
    # the "9" once let a different product from the same brand match. The 9 is
    # the product.
    return [t for t in re.split(r"[^a-z0-9]+", text.lower())
            if t and t not in NOISE and (len(t) > 1 or t.isdigit())]


def _slug_of(url: str, base: str = "") -> str:
    """The product slug alone. Matching against the whole URL is a trap: every
    one of these retailers appends a numeric id (`/-/A-13567789`,
    `/product/10041249`), so a query containing "9" matched an OXO measuring
    cup on the strength of a digit inside a Target product id."""
    path = url[len(base):] if base and url.startswith(base) else url
    path = re.sub(r"^https?://[^/]+", "", path).split("?")[0].split("#")[0]
    return re.sub(r"^/(p|product)/", "", path).split("/")[0]


def relevance(name: str, url: str, base: str = ""):
    """Does this PDP plausibly point at the product that was asked for?

    Zappos sells shoes. Searched for "Bose QuietComfort" it returns a golf bag,
    because a retailer with no match shows you its bestsellers rather than an
    empty page — and a bestseller parses as a product exactly like a real hit
    does. That is the failure this guards, and it is worse than returning
    nothing: a plausible wrong link gets clicked.

    Rule: the brand must appear, and at least half the remaining identifying
    tokens. Returns (ok, matched_fraction).
    """
    want = _tokens(name)
    if not want:
        return True, 1.0
    slug = _slug_of(url, base).lower()
    brand, rest = want[0], want[1:]
    if brand not in slug:
        return False, 0.0

    # A token carrying a digit is the model number, and it is the whole
    # identity: "sony wh-1000xm4" against a wh-1000xm5 slug matches the brand
    # and the meaningless "wh" fragment, which is half the tokens and passed a
    # simple ratio test. It is the wrong headphones, one generation out, at a
    # different price. So if the name names a model, the slug must carry it.
    models = [t for t in rest if any(c.isdigit() for c in t)]
    if models and not any(t in slug for t in models):
        return False, 0.0

    rest = [t for t in rest if len(t) > 2 or t.isdigit()]

    if not rest:
        return True, 1.0
    hit = sum(1 for t in rest if t in slug)
    return hit / len(rest) >= 0.5, hit / len(rest)


def resolve(query: str, retailer: str, limit: int = 8, strict: bool = False,
            rejected: list = None):
    cfg = RETAILERS[retailer]
    url = cfg["search"].format(q=urllib.parse.quote_plus(query))
    soup = BeautifulSoup(render(url, cfg["wait"]), "html.parser")
    pat = re.compile(cfg["pdp"])

    results, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not pat.match(href):
            continue
        full = cfg["base"] + href.split("#")[0]
        if full in seen:
            continue
        seen.add(full)
        # The product name comes from the URL slug, not the anchor text.
        # Anchor text on a retail card is whatever the card's widget happens to
        # be — a colour swatch, "9 more colors", "Rating 4.6 out of 5 stars" —
        # and differs per card on the same page. The slug is the product,
        # every time, on all three of these sites.
        path = full[len(cfg["base"]):].split("?")[0]
        slug = re.sub(r"^/(p|product)/", "", path).split("/")[0]
        title = slug.replace("-", " ").strip().title()
        # Keep the anchor label separately when it carries price or rating,
        # which is real information the slug does not have.
        label = re.sub(r"\s+", " ", (a.get("aria-label") or a.get_text(" ", strip=True) or "")).strip()
        ok, score = relevance(query, full, cfg["base"])
        if strict and not ok:
            # Keep the near-misses. "The retailer does not stock that model, but
            # stocks its successor" is what the person actually wanted to know,
            # and silently dropping it looks like the search failed.
            # Only record it as a near-miss if the BRAND matched. A match on one
            # generic word ("mini") from another brand makes a near-miss list
            # worse than none.
            # Brand alone is not enough when the brand is a common word:
            # "Micro Kickboard Mini" still offered a "Micro Mini Skirt" at
            # Zappos. Require it to share something beyond the brand too.
            want = _tokens(query)
            brand_ok = bool(want) and want[0] in _slug_of(full, cfg["base"]).lower()
            if rejected is not None and brand_ok and score >= 0.3:
                rejected.append({"retailer": retailer, "url": full,
                                 "title": title[:120]})
            continue
        results.append({"retailer": retailer, "url": full,
                        "title": title[:200], "label": label[:160],
                        "match": round(score, 2)})
        if len(results) >= limit:
            break
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query")
    ap.add_argument("--retailer", action="append", choices=sorted(RETAILERS),
                    help="repeatable; default is every supported retailer")
    ap.add_argument("--limit", type=int, default=6, help="results per retailer")
    ap.add_argument("--strict", action="store_true",
                    help="drop results whose URL does not carry the query's "
                         "brand and half its identifying words — a retailer "
                         "with no match shows bestsellers, not an empty page")
    ap.add_argument("--check", action="store_true",
                    help="re-open each URL in the browser and report its status")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    retailers = args.retailer or sorted(RETAILERS)
    out, errors, fallbacks = [], {}, []
    near = []
    for r in retailers:
        try:
            found = resolve(args.query, r, args.limit, args.strict, near)
        except Exception as e:
            errors[r] = str(e)[:200]
            found = []
        if found:
            out.extend(found)
        else:
            # The rule: when a deep URL
            # cannot be resolved, never guess one — hand back the retailer's
            # own search URL, which is always valid and lets a person finish
            # the job in one click. A guessed PDP is a 404 wearing a product
            # name.
            cfg = RETAILERS[r]
            close = [n["title"] for n in near if n["retailer"] == r][:2]
            fallbacks.append({
                "retailer": r,
                "search_url": cfg["search"].format(q=urllib.parse.quote_plus(args.query)),
                "reason": errors.get(r) or (
                    "does not stock this model" if close
                    else "search page returned no product links"),
                "closest": close,
            })

    if args.check:
        for item in out:
            item["check"] = check(item["url"])

    if args.json:
        print(json.dumps({"query": args.query, "results": out,
                          "fallbacks": fallbacks, "errors": errors}, indent=2))
        return 0 if out else 1

    for r in retailers:
        rows = [x for x in out if x["retailer"] == r]
        print(f"== {r} ({len(rows)}) ==")
        if r in errors:
            print(f"   FAILED: {errors[r]}")
        for x in rows:
            mark = ""
            if "check" in x:
                c = x["check"]
                mark = f" [{c.get('status')}]" if c["ok"] else f" [DEAD {c.get('status')}]"
            print(f"   {x['title'][:80]}{mark}")
            if x.get("label") and x["label"].lower() not in x["title"].lower():
                print(f"     {x['label'][:110]}")
            print(f"     {x['url']}")
        print()
    for f in fallbacks:
        print(f"== {f['retailer']} — no PDP resolved ==")
        print(f"   {f['reason']}")
        for c in f.get("closest", []):
            print(f"   closest: {c}")
        print(f"   search instead: {f['search_url']}")
        print()
    if BLOCKED:
        print("not supported: " + ", ".join(f"{k} ({v})" for k, v in BLOCKED.items()))
    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main())
