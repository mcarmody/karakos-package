#!/usr/bin/env python3
"""classify-usage.py — rollup for logs/classify-usage.jsonl (MÁHANAXAR,
specs/2026-09-28-mahanaxar-unified-classifier.md): the single usage log
every lib/classify.py-backed classifier call (Jev, Haiku, local) writes to.

Also: caller x kind (boolean vs choice) call counts, and per caller the
distribution of chosen options and mean confidence for kind=choice calls.

Rollup: day x caller x layer — call count, Jev success rate, fallback
count, p50/p95 latency of whichever layer answered. Plus the live Vercel AI
Gateway credit balance (GET /v1/credits), since that's the actual point of
tracking Jev usage in the first place.

Pi and desktop each write their OWN copy of the log (the split is by host,
per the spec) — `--host pi` reads the Pi's copy over `ssh pi` instead of
this host's local file (via `git-remote`-style ssh, not a copy-in).

Usage:
  bin/classify-usage.py                 # plain text, this host's log
  bin/classify-usage.py --json
  bin/classify-usage.py --host pi
  bin/classify-usage.py --log PATH      # explicit log file (tests)
  bin/classify-usage.py --no-credits    # skip the /v1/credits call
  bin/classify-usage.py --since 2026-10-07T20:52:00Z   # drop records older than this
  bin/classify-usage.py --include-rotated  # also read <log>.1 (older rotated copy)
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
import hosts as _hosts  # noqa: E402
WORKSPACE = _paths.home()
sys.path.insert(0, str(WORKSPACE / "lib"))

DEFAULT_LOG = _paths.logs() / "classify-usage.jsonl"
PI_SSH_ALIAS = "pi"
PI_LOG_PATH = _hosts.workspace("pi") + "/logs/classify-usage.jsonl"


def _read_local(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _read_over_ssh(alias: str, remote_path: str, timeout: int = 20) -> list[dict]:
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias,
             "cat", remote_path],
            capture_output=True, text=True, timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        print(f"error: could not read {remote_path} on {alias}: {e}", file=sys.stderr)
        return []
    if r.returncode != 0:
        # Most common case: the file doesn't exist yet on that host.
        return []
    out = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _parse_ts(value) -> datetime | None:
    """ISO-8601 timestamp to an aware datetime (naive input read as UTC).
    Returns None for anything that does not parse."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _since_arg(value: str) -> datetime:
    dt = _parse_ts(value)
    if dt is None:
        raise argparse.ArgumentTypeError(f"not an ISO timestamp: {value!r}")
    return dt


def filter_since(records: list[dict], since: datetime) -> list[dict]:
    """Keep records whose `ts` is >= since. Records whose ts cannot be
    parsed are dropped, since they cannot be placed relative to the cutoff."""
    out = []
    for rec in records:
        ts = _parse_ts(rec.get("ts"))
        if ts is not None and ts >= since:
            out.append(rec)
    return out


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * pct
    f = int(k)
    c = min(f + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] + (s[c] - s[f]) * (k - f)


def rollup(records: list[dict]) -> dict:
    """day -> caller -> layer -> stats."""
    buckets: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: {
        "calls": 0, "latencies_ms": [], "jev_attempts": 0, "jev_successes": 0,
        "fallbacks": 0,
    })))
    for rec in records:
        ts = rec.get("ts") or ""
        day = ts.split("T")[0] if "T" in ts else (ts[:10] or "unknown")
        caller = rec.get("caller") or "unknown"
        layer = rec.get("layer_answered")
        layers_tried = rec.get("layers_tried") or []
        per_layer = rec.get("per_layer") or {}

        bucket = buckets[day][caller][layer or "none"]
        bucket["calls"] += 1
        if layer and isinstance(per_layer.get(layer), dict):
            lat = per_layer[layer].get("latency_ms")
            if isinstance(lat, (int, float)):
                bucket["latencies_ms"].append(float(lat))

        if "jev" in layers_tried:
            # Attribute the Jev attempt to the caller/day regardless of
            # which layer ultimately answered, so success-rate and
            # fallback counts read per caller/day rather than only per
            # answering-layer bucket.
            jev_bucket = buckets[day][caller].setdefault(
                "_jev_summary", {"calls": 0, "latencies_ms": [], "jev_attempts": 0,
                                 "jev_successes": 0, "fallbacks": 0})
            jev_bucket["jev_attempts"] += 1
            if layer == "jev":
                jev_bucket["jev_successes"] += 1
            else:
                jev_bucket["fallbacks"] += 1

    return buckets


def _summarize(buckets: dict) -> list[dict]:
    rows = []
    for day in sorted(buckets):
        for caller in sorted(buckets[day]):
            for layer, stats in sorted(buckets[day][caller].items()):
                if layer == "_jev_summary":
                    continue
                p50 = _percentile(stats["latencies_ms"], 0.50)
                p95 = _percentile(stats["latencies_ms"], 0.95)
                rows.append({
                    "day": day, "caller": caller, "layer": layer,
                    "calls": stats["calls"],
                    "p50_latency_ms": round(p50, 1) if p50 is not None else None,
                    "p95_latency_ms": round(p95, 1) if p95 is not None else None,
                })
            jev = buckets[day][caller].get("_jev_summary")
            if jev and jev["jev_attempts"]:
                rate = jev["jev_successes"] / jev["jev_attempts"]
                rows.append({
                    "day": day, "caller": caller, "layer": "jev-summary",
                    "jev_attempts": jev["jev_attempts"],
                    "jev_successes": jev["jev_successes"],
                    "jev_success_rate": round(rate, 3),
                    "fallbacks": jev["fallbacks"],
                })
    return rows


def kind_summary(records: list[dict]) -> list[dict]:
    """caller x kind call counts. Records written before the `kind` field
    existed are boolean/score calls, so a missing kind reads as "boolean"."""
    counts: dict = defaultdict(int)
    for rec in records:
        counts[(rec.get("caller") or "unknown", rec.get("kind") or "boolean")] += 1
    return [{"caller": c, "kind": k, "calls": n} for (c, k), n in sorted(counts.items())]


def kind_totals(kinds: list[dict]) -> dict:
    """Sum the kind_summary rows: calls per kind, and the grand total."""
    by_kind: dict = defaultdict(int)
    for row in kinds:
        by_kind[row["kind"]] += row["calls"]
    return {"by_kind": dict(sorted(by_kind.items())),
            "total": sum(by_kind.values())}


def choice_distribution(records: list[dict]) -> list[dict]:
    """Per caller, over kind=choice records: how often each option was
    chosen, how many calls failed outright (no choice), and the mean
    confidence of the calls that reported one."""
    agg: dict = defaultdict(lambda: {"calls": 0, "failed": 0, "choices": defaultdict(int),
                                     "conf": []})
    for rec in records:
        if rec.get("kind") != "choice":
            continue
        a = agg[rec.get("caller") or "unknown"]
        a["calls"] += 1
        ch = rec.get("choice")
        if ch is None:
            a["failed"] += 1
        else:
            a["choices"][ch] += 1
        conf = rec.get("confidence")
        if isinstance(conf, (int, float)) and not isinstance(conf, bool):
            a["conf"].append(float(conf))
    rows = []
    for caller in sorted(agg):
        a = agg[caller]
        rows.append({
            "caller": caller, "calls": a["calls"], "failed": a["failed"],
            "choices": dict(sorted(a["choices"].items(), key=lambda kv: (-kv[1], kv[0]))),
            "mean_confidence": round(statistics.mean(a["conf"]), 3) if a["conf"] else None,
        })
    return rows


def get_credits() -> dict | None:
    """Live Vercel AI Gateway balance, GET /v1/credits — best-effort, never
    raises (a rollup that can't reach the gateway should still print)."""
    try:
        import classify as cl
    except ImportError:
        return None
    key = cl.load_key()
    if not key:
        return {"error": "no AI Gateway key configured"}
    try:
        resp = cl.requests.get(
            cl.AI_GATEWAY_CREDITS_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
    except cl.requests.RequestException as e:
        return {"error": f"request failed: {e}"}
    if resp.status_code != 200:
        return {"error": f"http {resp.status_code}"}
    try:
        return resp.json()
    except ValueError as e:
        return {"error": f"bad response shape: {e}"}


def _print_text(rows: list[dict], credits: dict | None,
                kinds: list[dict] | None = None,
                choices: list[dict] | None = None,
                totals: dict | None = None) -> None:
    if not rows:
        print("no classify-usage.jsonl records found")
    else:
        print(f"{'day':<12} {'caller':<30} {'layer':<14} {'calls':>6} "
              f"{'p50 ms':>8} {'p95 ms':>8}  extra")
        for row in rows:
            if row["layer"] == "jev-summary":
                extra = (f"jev_success_rate={row['jev_success_rate']:.0%} "
                         f"fallbacks={row['fallbacks']} "
                         f"attempts={row['jev_attempts']}")
                print(f"{row['day']:<12} {row['caller']:<30} {row['layer']:<14} "
                      f"{'':>6} {'':>8} {'':>8}  {extra}")
            else:
                p50 = f"{row['p50_latency_ms']:.0f}" if row['p50_latency_ms'] is not None else "-"
                p95 = f"{row['p95_latency_ms']:.0f}" if row['p95_latency_ms'] is not None else "-"
                print(f"{row['day']:<12} {row['caller']:<30} {row['layer']:<14} "
                      f"{row['calls']:>6} {p50:>8} {p95:>8}")
    if kinds:
        print()
        print(f"{'caller':<30} {'kind':<10} {'calls':>6}")
        for k in kinds:
            print(f"{k['caller']:<30} {k['kind']:<10} {k['calls']:>6}")
        if totals:
            for kind, n in totals["by_kind"].items():
                print(f"total {kind}: {n}")
            print(f"total: {totals['total']}")
    if choices:
        print()
        print("choice distribution per caller:")
        for c in choices:
            dist = ", ".join(f"{k}={n}" for k, n in c["choices"].items()) or "-"
            conf = f"{c['mean_confidence']:.2f}" if c["mean_confidence"] is not None else "-"
            print(f"  {c['caller']:<30} calls={c['calls']} failed={c['failed']} "
                  f"mean_conf={conf}  {dist}")
    print()
    if credits is None:
        print("gateway credits: (skipped)")
    elif "error" in credits:
        print(f"gateway credits: error — {credits['error']}")
    else:
        print(f"gateway credits: {json.dumps(credits)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="JSON output instead of plain text")
    ap.add_argument("--host", choices=["local", "pi"], default="local",
                     help="local log (default) or the Pi's copy over ssh")
    ap.add_argument("--log", type=Path, default=None,
                     help="explicit log file path (overrides --host, for tests)")
    ap.add_argument("--no-credits", action="store_true",
                     help="skip the live /v1/credits call")
    ap.add_argument("--since", type=_since_arg, default=None, metavar="ISO",
                     help="only records with ts >= ISO (e.g. 2026-10-07T20:52:00Z)")
    ap.add_argument("--include-rotated", action="store_true",
                     help="also read the rotated <log>.1 and prepend its records")
    args = ap.parse_args()

    if args.log is not None:
        records = _read_local(args.log)
        if args.include_rotated:
            records = _read_local(Path(f"{args.log}.1")) + records
    elif args.host == "pi":
        records = _read_over_ssh(PI_SSH_ALIAS, PI_LOG_PATH)
        if args.include_rotated:
            records = _read_over_ssh(PI_SSH_ALIAS, PI_LOG_PATH + ".1") + records
    else:
        records = _read_local(DEFAULT_LOG)
        if args.include_rotated:
            records = _read_local(Path(f"{DEFAULT_LOG}.1")) + records

    if args.since is not None:
        records = filter_since(records, args.since)

    rows = _summarize(rollup(records))
    kinds = kind_summary(records)
    totals = kind_totals(kinds)
    choices = choice_distribution(records)
    credits = None if args.no_credits else get_credits()

    if args.json:
        print(json.dumps({"rows": rows, "kinds": kinds, "kind_totals": totals,
                          "choice_distribution": choices, "credits": credits}, indent=2))
    else:
        _print_text(rows, credits, kinds, choices, totals)
    return 0


if __name__ == "__main__":
    sys.exit(main())
