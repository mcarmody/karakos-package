#!/usr/bin/env python3
"""Search for GIFs: Giphy if a key is set, else Tenor's public search page.

Usage: bin/gif-search.py "<query>" [--limit N] [--json]
Prints one line per result, `slug<TAB>url` (or a JSON list with --json).
Exit 0 with results, 1 with none.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
import gif_search  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("query")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--json", action="store_true", help="print a JSON list of result dicts")
    args = ap.parse_args()
    results = gif_search.search(args.query, limit=args.limit)
    if not results:
        return 1
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"{r['slug']}\t{r['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
