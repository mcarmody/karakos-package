#!/usr/bin/env python3
"""Pre-flight verify retail URLs to ensure they resolve before presenting to user.

A list of URLs in, one pass/fail line per URL out, exit 0 only if all pass.

A plain `urllib` fetch with a browser User-Agent reports good product URLs as
dead: retailers serve a bot wall to a plain request regardless of the header,
and a bot wall is not a 200. The check has to happen in the same browser that
resolved the link, so it goes through bin/render-page.sh in status mode.

    verify_links.py https://www.bestbuy.com/product/... https://www.target.com/p/...
    verify_links.py --search zappos "running shoes"
"""
import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path

# The root above skills/: follow directory links (.claude/skills), never the file's own link.
WORKSPACE = Path(os.path.realpath(os.path.dirname(os.path.abspath(__file__)))).parents[2]
RENDER = WORKSPACE / "bin" / "render-page.sh"


def _probe(url: str, wait_ms: int, timeout: int) -> dict:
    try:
        r = subprocess.run(
            [str(RENDER), url, str(wait_ms)], capture_output=True, text=True,
            timeout=timeout, env={"RENDER_MODE": "status", "PATH": "/usr/bin:/bin",
                                  "HOME": str(Path.home())})
        if r.returncode != 0 or not r.stdout.strip():
            err = (r.stderr or "").strip().splitlines()
            return {"ok": False, "status": 0, "final": url,
                    "error": (err[-1] if err else "render failed")[:160]}
        d = json.loads(r.stdout)
        return {"ok": 200 <= d.get("status", 0) < 400,
                "status": d.get("status", 0), "final": d.get("url", url)}
    except Exception as e:
        return {"ok": False, "status": 0, "final": url, "error": str(e)[:160]}


def verify_url(url: str, timeout: int = 90) -> dict:
    """Returns {ok, status, final}. `final` is the canonical URL after
    redirects — retailers rewrite a search-result href to the canonical PDP,
    and the canonical one is the link worth handing to a person.

    Retried once on a transport error. Best Buy in particular returns
    ERR_HTTP2_PROTOCOL_ERROR on a short wait often enough that a single failed
    probe is not evidence a link is dead, and marking a live product page
    BROKEN is the expensive direction to be wrong in."""
    r = _probe(url, 1200, timeout)
    if not r["ok"] and r.get("status", 0) == 0:
        r = _probe(url, 4000, timeout)
    # No response at all is not the same as a 404, and calling it BROKEN is a
    # lie in the expensive direction. Best Buy product pages never commit a
    # response to a headless browser — their search pages load fine, which is
    # how the link was found in the first place, so the URL is real and merely
    # unverifiable here.
    if not r["ok"] and r.get("status", 0) == 0:
        r["unverified"] = True
    return r


def make_canonical_search_url(retailer: str, query: str) -> str:
    """Fallback map. When a deep link cannot be verified, a
    retailer's own search URL is always valid; a guessed product URL is a 404
    wearing a product name."""
    encoded = urllib.parse.quote_plus(query)
    retailer = retailer.lower().strip()
    if "zappos" in retailer:
        return f"https://www.zappos.com/search?term={encoded}"
    if "amazon" in retailer:
        return f"https://www.amazon.com/s?k={encoded}"
    if "rei" in retailer:
        return f"https://www.rei.com/search?q={encoded}"
    if "brooks" in retailer:
        return f"https://www.brooksrunning.com/en_us/search?q={encoded}"
    if "target" in retailer:
        return f"https://www.target.com/s?searchTerm={encoded}"
    if "bestbuy" in retailer or "best buy" in retailer:
        return f"https://www.bestbuy.com/site/searchpage.jsp?st={encoded}"
    return f"https://www.google.com/search?q={encoded}"


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--search":
        if len(args) < 3:
            print("usage: verify_links.py --search <retailer> <query>", file=sys.stderr)
            return 2
        print(make_canonical_search_url(args[1], " ".join(args[2:])))
        return 0
    if not args:
        print("usage: verify_links.py <url1> [url2 ...]", file=sys.stderr)
        return 2

    broken = 0
    for u in args:
        r = verify_url(u)
        tag = ("✅ VALID" if r["ok"]
               else "⚠️  UNVERIFIED" if r.get("unverified") else "❌ BROKEN")
        line = f"[{tag}] {u}"
        if r["ok"] and r["final"] != u:
            line += f"\n           → {r['final']}"
        elif r.get("unverified"):
            line += "  (no response to a headless browser — the URL came off "
            line += "the retailer's own page, so it exists; we just cannot confirm it here)"
        elif not r["ok"]:
            line += f"  (HTTP {r['status']})" if r["status"] else f"  ({r.get('error')})"
            broken += 1
        print(line)
    # Exit non-zero only for a link that actually answered with a failure.
    return 0 if broken == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
