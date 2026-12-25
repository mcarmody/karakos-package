#!/usr/bin/env python3
"""tool-output-baseline.py — tool-output cost and question rate, read straight
from session transcripts.

    tool-output-baseline.py             # last 7 days
    tool-output-baseline.py --days 14
    tool-output-baseline.py --days 3 --per-session

Companion to verbosity-report.sh. That report reads data/reply-lengths.jsonl,
which only carries tool_out_chars/questions for turns taken after the hook
change on 2026-08-05 — every earlier reply is missing the keys and is excluded
rather than counted as a zero. This script recomputes both numbers from the
transcripts themselves, so the "before" side of the comparison exists at all.

Use it for: the historical baseline, and as an independent cross-check that the
hook's live numbers are not drifting from what the transcripts actually say.

Origin: output tokens were being spent to be complete instead of asking what was
actually needed, and most context growth per turn came from the agent's own tool
output (a whole PR diff pulled when a few grep hits were wanted).
"""
import argparse
import importlib.util
import os
import sys
import time
from pathlib import Path

HOOK = Path(os.path.abspath(__file__)).parent / "amos-drift-hook.py"
# The hook module owns parse_transcript; importing it keeps one parser rather
# than a second copy that quietly disagrees with the live one.
_spec = importlib.util.spec_from_file_location("_drift_hook", HOOK)
_hook = importlib.util.module_from_spec(_spec)
sys.modules["_drift_hook"] = _hook
_spec.loader.exec_module(_hook)

PROJECTS = Path.home() / ".claude/projects"
# The relay agent's own sessions — Amos talking to the principal and to other agents.
# This is the population the commitment is about.
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

def _encode_project_dir(p: Path) -> str:
    return str(p).replace("/", "-").replace(".", "-")

RELAY_DIR = _encode_project_dir(_paths.home() / "projects" / "pty-supervisor" / "agents" / "amos")
# Scripted work: heartbeats, cron `claude -p` runs, dispatched builds. 1,070
# sessions in the 7 days to 8/05 against the relay's 262, and long tool output
# is the point of most of them — averaged together they bury the
# conversational signal, the same mistake verbosity-report.sh made with batch
# turns until 8/04. Off by default, available behind --all.
BATCH_DIR = _encode_project_dir(_paths.home())


def pct(vals, p):
    s = sorted(vals)
    if not s:
        return 0
    return s[min(len(s) - 1, int(round((p / 100) * (len(s) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--per-session", action="store_true",
                    help="one line per session before the aggregate")
    ap.add_argument("--all", action="store_true",
                    help="include scripted/batch sessions (heartbeats, cron, builds)")
    args = ap.parse_args()

    cut = time.time() - args.days * 86400
    dirs = [RELAY_DIR] + ([BATCH_DIR] if args.all else [])
    paths = []
    for d in dirs:
        p = PROJECTS / d
        if p.is_dir():
            paths += [f for f in p.glob("*.jsonl") if f.stat().st_mtime >= cut]

    if not paths:
        print(f"no Amos transcripts modified in the last {args.days:g} days")
        return 0

    rows = []
    for p in sorted(paths, key=lambda f: f.stat().st_mtime):
        try:
            turns = _hook.parse_transcript(p)
        except Exception as e:
            print(f"  ! {p.name[:8]}: parse failed ({e})", file=sys.stderr)
            continue
        # A turn with no tools spent nothing on tool output and would drag the
        # median toward zero — the question is how heavy the tool-using turns
        # are. Question rate is over ALL turns, since choosing not to ask is
        # exactly the behaviour being measured.
        sess = [{"chars": t.get("tool_out_chars", 0),
                 "calls": len(t.get("tools") or []),
                 "questions": _hook._visible_reply(t["assistant_text"]).count("?")}
                for t in turns]
        rows += sess
        if args.per_session and sess:
            tooled = [r["chars"] for r in sess if r["calls"]]
            print(f"  {p.name[:8]}  turns={len(sess):3d}  "
                  f"median tool-out={pct(tooled, 50):7,}  "
                  f"q/turn={sum(r['questions'] for r in sess)/len(sess):.2f}")

    if not rows:
        print("transcripts found but no parseable turns")
        return 0

    tooled = [r["chars"] for r in rows if r["calls"]]
    qs = [r["questions"] for r in rows]

    if args.per_session:
        print()
    scope = "relay + scripted" if args.all else "relay sessions"
    print(f"── tool-output baseline — last {args.days:g} days, {scope}, "
          f"{len(paths)} sessions, {len(rows)} turns ──")
    print(f"turns using tools   {len(tooled)} ({100*len(tooled)/len(rows):.0f}%)")
    if tooled:
        print(f"median chars/turn   {pct(tooled, 50):,} (~{pct(tooled, 50)//4:,} tokens)")
        print(f"90th percentile     {pct(tooled, 90):,} (~{pct(tooled, 90)//4:,} tokens)")
        print(f"worst turn          {max(tooled):,} (~{max(tooled)//4:,} tokens)")
        over = sum(1 for c in tooled if c > 20000)
        print(f"over 20k chars      {over} ({100*over/len(tooled):.0f}% of tool turns)")
        print(f"total               {sum(tooled):,} chars (~{sum(tooled)//4:,} tokens)")
    print()
    print(f"replies with a '?'  {sum(1 for q in qs if q)} "
          f"({100*sum(1 for q in qs if q)/len(qs):.0f}%)")
    print(f"question marks      {sum(qs)} ({sum(qs)/len(qs):.2f} per turn)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
