#!/usr/bin/env python3
"""capability-index.py -- build or query the workspace capability index (data/capabilities.json).

  capability-index.py                  regenerate data/capabilities.json (nightly cron)
  capability-index.py --query X [--kind K] [--limit N]
  capability-index.py --stats          counts per kind from the existing index

Names only for credentials; see lib/capability_index.py.
"""
import argparse
import json
import os
import sys
from pathlib import Path

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(WORKSPACE / "lib"))
import capability_index as ci  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--query", help="keyword lookup against the existing index")
    ap.add_argument("--kind", choices=ci.KINDS)
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--no-ha", action="store_true", help="skip Home Assistant")
    ap.add_argument("--out", default=str(WORKSPACE / ci.OUTPUT_REL))
    a = ap.parse_args(argv)

    if a.query is not None or a.kind or a.stats:
        index = ci.load_index(a.out)
        if index is None:
            print("no index at %s; run without arguments to generate it" % a.out, file=sys.stderr)
            return 1
        if a.stats:
            print(json.dumps(index["counts"], indent=1))
            return 0
        results, total = ci.query_index(index, a.query, a.kind, a.limit)
        print(ci.format_results(results, total, index))
        return 0

    index = ci.build_index(root=WORKSPACE, ha_states=[] if a.no_ha else "auto")
    ci.write_index(index, a.out)
    print(json.dumps({"out": a.out, "counts": index["counts"], "notes": index["notes"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
