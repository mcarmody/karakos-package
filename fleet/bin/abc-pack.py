#!/usr/bin/env python3
"""
abc-pack.py — build the blind judging pack for a voice A/B/C test run
(specs/2026-09-01-amos-voice-abc-test.md, item 6).

Reads every data/abc/<run-id>/<arm>-<model>.jsonl file a run produced,
groups replies by battery prompt, and writes one markdown document per
prompt showing all captured replies for that prompt in shuffled order with
the arm and model stripped out. The answer key (which shuffled label maps
to which arm/model) goes to data/abc/<run-id>/key.json — never into the
documents themselves, so reading the pack can't spoil the blind.

Usage:
  bin/abc-pack.py --run-id <run-id>
  bin/abc-pack.py --run-id <run-id> --out-dir /custom/path

See also: bin/abc-run.py (produces the jsonl this reads),
bin/abc-score.py (tallies the principal's picks against key.json).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import random
import string
import sys

_LIB_DIR = str(pathlib.Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

HERE = pathlib.Path(os.path.abspath(__file__)).parent
WORKSPACE = HERE.parent
DEFAULT_ABC_DIR = _paths.data() / "abc"

LABELS = list(string.ascii_uppercase)  # up to 26 replies per prompt; 12 is the max here


def load_run(run_dir: pathlib.Path) -> dict[int, list[dict]]:
    """{prompt_id: [row, row, ...]} across every <arm>-<model>.jsonl in run_dir."""
    by_prompt: dict[int, list[dict]] = {}
    jsonl_files = sorted(run_dir.glob("*.jsonl"))
    if not jsonl_files:
        raise SystemExit(f"no *.jsonl files in {run_dir} — run bin/abc-run.py first")
    for f in jsonl_files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            by_prompt.setdefault(row["prompt_id"], []).append(row)
    return by_prompt


def build_pack(run_id: str, out_dir: pathlib.Path, seed: int | None) -> None:
    run_dir = DEFAULT_ABC_DIR / run_id
    by_prompt = load_run(run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)  # seed=None -> os.urandom-seeded, genuinely random each run
    key: dict[str, dict[str, str]] = {}
    index_lines = [f"# Voice A/B/C test — judging pack ({run_id})", ""]

    for prompt_id in sorted(by_prompt):
        rows = by_prompt[prompt_id]
        shuffled = rows[:]
        rng.shuffle(shuffled)
        if len(shuffled) > len(LABELS):
            raise SystemExit(f"prompt {prompt_id}: {len(shuffled)} replies, only "
                              f"{len(LABELS)} labels available")
        labels = LABELS[: len(shuffled)]

        prompt_text = rows[0]["prompt"]
        category = rows[0].get("category", "")
        doc_lines = [
            f"# Prompt {prompt_id}" + (f" — {category}" if category else ""),
            "",
            f"> {prompt_text}",
            "",
        ]
        key[str(prompt_id)] = {}
        for label, row in zip(labels, shuffled):
            key[str(prompt_id)][label] = {
                "arm": row["arm"], "model_key": row["model_key"],
                "resolved_model": row.get("resolved_model"),
            }
            reply = (row.get("reply") or "").strip() or "_(no reply captured)_"
            doc_lines += [f"## {label}", "", reply, ""]

        doc_path = out_dir / f"prompt-{prompt_id:02d}.md"
        doc_path.write_text("\n".join(doc_lines), encoding="utf-8")
        index_lines.append(f"- [Prompt {prompt_id}"
                            f"{f' — {category}' if category else ''}]"
                            f"(prompt-{prompt_id:02d}.md)")

    (out_dir / "index.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    key_path = run_dir / "key.json"
    key_path.write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")

    print(f"[abc-pack] wrote {len(by_prompt)} prompt documents to {out_dir}")
    print(f"[abc-pack] wrote index to {out_dir / 'index.md'}")
    print(f"[abc-pack] wrote answer key to {key_path} — do not open before judging")


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True, help="matches bin/abc-run.py's --run-id")
    ap.add_argument("--out-dir", type=pathlib.Path, default=None,
                     help="default: data/abc/<run-id>/pack/")
    ap.add_argument("--seed", type=int, default=None,
                     help="fix the shuffle for a reproducible pack (default: random)")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    out_dir = args.out_dir or (DEFAULT_ABC_DIR / args.run_id / "pack")
    build_pack(args.run_id, out_dir, args.seed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
