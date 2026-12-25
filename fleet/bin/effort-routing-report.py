#!/usr/bin/env python3
"""Summarise logs/effort-routing.jsonl (written by lib/effort_router.py).

Per agent: row count, verdict mix, would_flip count, classifier failure rate
(rows with no floored_by whose layer is null), and p95 latency_ms.

  effort-routing-report.py          # human-readable table
  effort-routing-report.py --json   # one JSON object keyed by agent
"""
import argparse
import collections
import json
import math
import os
import pathlib
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = pathlib.Path(os.path.abspath(__file__)).parent.parent
LOG_PATH = _paths.logs() / "effort-routing.jsonl"


def p95(values):
    if not values:
        return None
    vals = sorted(values)
    idx = max(0, math.ceil(0.95 * len(vals)) - 1)
    return vals[idx]


def load_rows(path):
    rows = []
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return rows


def summarise(rows):
    by_agent = collections.OrderedDict()
    for r in rows:
        agent = r.get("agent", "?")
        a = by_agent.setdefault(agent, {
            "rows": 0, "verdicts": collections.Counter(), "would_flip": 0,
            "classifier_rows": 0, "classifier_failures": 0, "latencies": [],
        })
        a["rows"] += 1
        a["verdicts"][str(r.get("verdict"))] += 1
        if r.get("would_flip"):
            a["would_flip"] += 1
        if r.get("floored_by") is None:
            a["classifier_rows"] += 1
            if r.get("layer") is None:
                a["classifier_failures"] += 1
        if isinstance(r.get("latency_ms"), (int, float)):
            a["latencies"].append(float(r["latency_ms"]))

    out = {}
    for agent, a in by_agent.items():
        out[agent] = {
            "rows": a["rows"],
            "verdicts": dict(a["verdicts"]),
            "would_flip": a["would_flip"],
            "classifier_rows": a["classifier_rows"],
            "classifier_failures": a["classifier_failures"],
            "classifier_failure_rate": (
                round(a["classifier_failures"] / a["classifier_rows"], 3)
                if a["classifier_rows"] else None
            ),
            "p95_latency_ms": p95(a["latencies"]),
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--log", default=str(LOG_PATH), help="path to effort-routing.jsonl")
    args = ap.parse_args(argv)

    summary = summarise(load_rows(args.log))
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if not summary:
        print(f"no rows in {args.log}")
        return 0
    for agent, s in summary.items():
        mix = ", ".join(f"{k}={v}" for k, v in sorted(s["verdicts"].items()))
        rate = "n/a" if s["classifier_failure_rate"] is None else f"{s['classifier_failure_rate']:.1%}"
        p95v = "n/a" if s["p95_latency_ms"] is None else f"{s['p95_latency_ms']:.1f}"
        print(f"{agent}")
        print(f"  rows:                 {s['rows']}")
        print(f"  verdict mix:          {mix}")
        print(f"  would_flip:           {s['would_flip']}")
        print(f"  classifier failures:  {s['classifier_failures']}/{s['classifier_rows']} ({rate})")
        print(f"  p95 latency (ms):     {p95v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
