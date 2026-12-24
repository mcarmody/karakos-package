#!/usr/bin/env python3
"""
abc-score.py — tally the principal's picks from a voice A/B/C judging pack
(specs/2026-09-01-amos-voice-abc-test.md, item 6).

Takes one winning label per battery prompt (the principal's judgment — no
model-graded rubric), looks each one up in data/abc/<run-id>/key.json (the
pack's answer key, produced by bin/abc-pack.py), and tallies wins by prompt
arm (control/a/b/c) and by model (sonnet/opus/gemini).

Usage:
  # picks as a JSON file: {"1": "C", "2": "A", ...} (prompt_id -> label)
  bin/abc-score.py --run-id <run-id> --picks-file picks.json

  # picks inline, one per prompt (fine in argv — single letters, not prose)
  bin/abc-score.py --run-id <run-id> --pick 1=C --pick 2=A --pick 3=F ...
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from collections import Counter

_LIB_DIR = str(pathlib.Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

HERE = pathlib.Path(os.path.abspath(__file__)).parent
WORKSPACE = HERE.parent
DEFAULT_ABC_DIR = _paths.data() / "abc"


def load_picks(args: argparse.Namespace) -> dict[str, str]:
    picks: dict[str, str] = {}
    if args.picks_file:
        picks.update(json.loads(args.picks_file.read_text(encoding="utf-8")))
    for item in (args.pick or []):
        if "=" not in item:
            raise SystemExit(f"--pick expects ID=LABEL, got {item!r}")
        pid, _, label = item.partition("=")
        picks[pid.strip()] = label.strip().upper()
    if not picks:
        raise SystemExit("no picks given — use --picks-file or --pick ID=LABEL")
    return picks


def score(run_id: str, picks: dict[str, str]) -> dict:
    key_path = DEFAULT_ABC_DIR / run_id / "key.json"
    key = json.loads(key_path.read_text(encoding="utf-8"))

    by_arm: Counter = Counter()
    by_model: Counter = Counter()
    by_prompt_result = []
    unmatched = []

    for prompt_id, label in picks.items():
        prompt_key = key.get(str(prompt_id))
        if prompt_key is None:
            unmatched.append({"prompt_id": prompt_id, "label": label,
                               "reason": "no such prompt_id in key.json"})
            continue
        entry = prompt_key.get(label.upper())
        if entry is None:
            unmatched.append({"prompt_id": prompt_id, "label": label,
                               "reason": f"no such label — valid: {sorted(prompt_key)}"})
            continue
        by_arm[entry["arm"]] += 1
        by_model[entry["model_key"]] += 1
        by_prompt_result.append({"prompt_id": prompt_id, "label": label,
                                  "arm": entry["arm"], "model_key": entry["model_key"],
                                  "resolved_model": entry.get("resolved_model")})

    return {
        "run_id": run_id, "n_picks": len(picks), "n_scored": len(by_prompt_result),
        "by_arm": dict(by_arm), "by_model": dict(by_model),
        "by_prompt": by_prompt_result, "unmatched": unmatched,
    }


def print_report(result: dict) -> None:
    print(f"[abc-score] run_id={result['run_id']} — {result['n_scored']}/"
          f"{result['n_picks']} picks scored")
    print("\nBy arm:")
    for arm, n in sorted(result["by_arm"].items(), key=lambda kv: -kv[1]):
        print(f"  {arm:<10} {n}")
    print("\nBy model:")
    for model, n in sorted(result["by_model"].items(), key=lambda kv: -kv[1]):
        print(f"  {model:<10} {n}")
    if result["unmatched"]:
        print("\nUnmatched picks (not counted):")
        for u in result["unmatched"]:
            print(f"  prompt {u['prompt_id']} label {u['label']!r}: {u['reason']}")


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--picks-file", type=pathlib.Path, default=None,
                     help='JSON {"prompt_id": "label", ...}')
    ap.add_argument("--pick", action="append", metavar="ID=LABEL",
                     help="one pick, repeatable")
    ap.add_argument("--out", type=pathlib.Path, default=None,
                     help="default: data/abc/<run-id>/scorecard.json")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    picks = load_picks(args)
    result = score(args.run_id, picks)
    print_report(result)
    out_path = args.out or (DEFAULT_ABC_DIR / args.run_id / "scorecard.json")
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"\n[abc-score] wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
