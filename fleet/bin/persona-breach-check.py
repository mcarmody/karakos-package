#!/usr/bin/env python3
"""Deterministic persona breach check over agents/herald/logs/persona-scores.jsonl.

Takes the last 3 records with n>0 and a numeric mean, averages their window
means without rounding, and prints exactly one line:

  INSUFFICIENT records=<k>
  BREACH mean=<4dp> windows=<m1>,<m2>,<m3> threshold=<t>
  OK mean=<4dp> windows=<m1>,<m2>,<m3> threshold=<t>

Always exits 0. Malformed lines are skipped.
"""
import argparse
import json
import os
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
DEFAULT_LOG = _paths.home() / "agents" / "herald" / "logs" / "persona-scores.jsonl"
WINDOW = 3


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def qualifying_means(path):
    means = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return means
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        n = rec.get("n")
        mean = rec.get("mean")
        if not _is_number(n) or n <= 0 or not _is_number(mean):
            continue
        means.append(float(mean))
    return means


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--threshold", type=float, default=5.0)
    args = parser.parse_args(argv)

    means = qualifying_means(args.log)
    if len(means) < WINDOW:
        print(f"INSUFFICIENT records={len(means)}")
        return 0

    window = means[-WINDOW:]
    overall = sum(window) / WINDOW
    label = "BREACH" if overall < args.threshold else "OK"
    windows = ",".join(repr(m) for m in window)
    print(f"{label} mean={overall:.4f} windows={windows} threshold={args.threshold!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
