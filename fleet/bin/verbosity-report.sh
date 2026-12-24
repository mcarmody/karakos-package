#!/usr/bin/env bash
# verbosity-report.sh — measure Amos's reply length and verbosity-rule rate.
#
#   verbosity-report.sh            # last 7 days
#   verbosity-report.sh --days 30
#
# Tracks verbosity, counterposing phrases ("not X, it's Y") and self-repetition.
#
# Baseline problem this solves: five weeks of drift-hook data showed a flat
# flag rate (39/25/38/43/31 per week) with ZERO verbosity signal in it, because
# nothing measured words. Flag counts have no denominator — you cannot tell a
# quiet week from a terse one. reply-lengths.jsonl logs every reply, flagged or
# not, so median and p90 length are real numbers rather than an impression.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

DAYS=7
[ "${1:-}" = "--days" ] && DAYS="${2:?--days needs a value}"
PRINCIPAL_NAME="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import principals as p; ids=p.principal_discord_ids(); m=p.principal_for(ids[0]) if ids else None; print((str(m.get("display") or "").split() or ["the principal"])[0] if m else "the principal")' "$KARAKOS_CORE/lib" 2>/dev/null || echo "the principal")"
export PRINCIPAL_NAME

python3 - "$DAYS" <<'PY'
import json, sys, time
from collections import Counter

days = float(sys.argv[1])
cut = time.time() - days * 86400
path = __import__("os").environ["KARAKOS_HOME"] + "/data/reply-lengths.jsonl"
name = __import__("os").environ.get("PRINCIPAL_NAME") or "the principal"

rows = []
try:
    for line in open(path):
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("ts", 0) >= cut:
            rows.append(d)
except FileNotFoundError:
    print(f"no data yet at {path} — instrumentation starts with the next reply")
    sys.exit(0)

if not rows:
    print(f"no replies logged in the last {days:g} days")
    sys.exit(0)


def pct(vals, p):
    s = sorted(vals)
    if not s:
        return 0
    k = min(len(s) - 1, int(round((p / 100) * (len(s) - 1))))
    return s[k]


# Headline is CONVERSATIONAL only. Batch turns (heartbeat, overnight) are long
# by design and are not what the verbosity rules target; averaging them together
# hid the real signal on 8/02–8/04. Batch is reported below, not discarded.
batch_rows = [r for r in rows if r.get("batch")]
rows = [r for r in rows if not r.get("batch")]

if not rows:
    print(f"no conversational replies in the last {days:g} days "
          f"({len(batch_rows)} batch turns logged)")
    sys.exit(0)

words = [r.get("words", 0) for r in rows]
vflag = [r for r in rows if r.get("verbosity_rules")]
allflag = [r for r in rows if r.get("rules")]
rc = Counter(rid for r in rows for rid in r.get("verbosity_rules", []))

print(f"── verbosity report — last {days:g} days ({name}-facing replies) ──")
print(f"replies logged      {len(rows)}")
print(f"median words        {pct(words, 50)}")
print(f"90th percentile     {pct(words, 90)}")
print(f"longest             {max(words)}")
print(f"over 120 words      {sum(1 for w in words if w > 120)} "
      f"({100*sum(1 for w in words if w > 120)/len(rows):.0f}%)")
if batch_rows:
    bw = [r.get("words", 0) for r in batch_rows]
    print(f"\n(excluded: {len(batch_rows)} batch/heartbeat turns, "
          f"median {pct(bw, 50)} / p90 {pct(bw, 90)} words)")
print()

# Added 2026-08-08. AMOS_DRIFT_RULES_OFF (ac928936, 8/06 14:15) gates all 21
# drift rules, and while it is set every rule count is a true zero. Printed
# undistinguished, that reads as perfect compliance on the days Amos was least
# supervised — the 8/07 column showed verbosity-flagged=0 against 43 replies
# over the ceiling. Detected from the data rather than hardcoded to the commit
# date, so this corrects itself whenever the flag flips back on: a day with
# replies over the ceiling and not one fire is a day the rules were not running.
CEILING = 120
def rules_off(day_rows):
    return (not any(r.get("verbosity_rules") for r in day_rows)
            and sum(1 for r in day_rows if r.get("words", 0) > CEILING) >= 5)

_by_day_tmp = {}
for r in rows:
    _by_day_tmp.setdefault(
        __import__("datetime").datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d"),
        []).append(r)
OFF_DAYS = {d for d, b in _by_day_tmp.items() if rules_off(b)}
measured = [r for r in rows
            if __import__("datetime").datetime.fromtimestamp(
                r["ts"]).strftime("%Y-%m-%d") not in OFF_DAYS]

den = measured or rows
print(f"verbosity-flagged   {len(vflag)} ({100*len(vflag)/len(den):.0f}% of "
      f"{len(den)} measured replies)")
print(f"  R14 counterposing {rc.get('R14', 0)}")
print(f"  R15 over-length   {rc.get('R15', 0)}")
print(f"  R16 self-repeat   {rc.get('R16', 0)}")
print(f"  R17 padded ask    {rc.get('R17', 0)}")
print()
print(f"any-rule flagged    {len(allflag)} ({100*len(allflag)/len(den):.0f}% of measured)")
if OFF_DAYS:
    print()
    print(f"!! drift rules OFF for {len(rows)-len(measured)} of {len(rows)} replies "
          f"({', '.join(sorted(OFF_DAYS))}) — AMOS_DRIFT_RULES_OFF.")
    print("   Rule counts above exclude those days. Word counts still include them:")
    print("   lengths are measured by the hook regardless, only the rules are gated.")

# Added 2026-08-05. Reply length is only half of it: the 8/05 peer agent exchange
# ran ~5,800 tokens of context growth per turn on tool output alone (a
# 1,062-line PR diff pulled when four grep hits were wanted), and asked 3
# questions across 18 messages against the peer's 15 across 40. Neither number
# existed, so neither could be shown improving. Rows predating the hook change
# have no key and are excluded rather than counted as zero.
tool_rows = [r for r in rows if "tool_out_chars" in r]
if tool_rows:
    chars = [r["tool_out_chars"] for r in tool_rows]
    calls = [r.get("tool_calls", 0) for r in tool_rows]
    print()
    print(f"── tool-output cost (n={len(tool_rows)} replies with the metric) ──")
    print(f"median chars/turn   {pct(chars, 50):,} (~{pct(chars, 50)//4:,} tokens)")
    print(f"90th percentile     {pct(chars, 90):,} (~{pct(chars, 90)//4:,} tokens)")
    print(f"worst turn          {max(chars):,} (~{max(chars)//4:,} tokens)")
    print(f"median tool calls   {pct(calls, 50)}")
    over = sum(1 for c in chars if c > 20000)
    print(f"over 20k chars      {over} ({100*over/len(tool_rows):.0f}% of turns)")

q_rows = [r for r in rows if "questions" in r]
if q_rows:
    asked = sum(1 for r in q_rows if r["questions"] > 0)
    print()
    print(f"── questions asked (n={len(q_rows)}) ──")
    print(f"replies with a '?'  {asked} ({100*asked/len(q_rows):.0f}%)")
    print(f"question marks      {sum(r['questions'] for r in q_rows)} "
          f"({sum(r['questions'] for r in q_rows)/len(q_rows):.2f} per reply)")
    print("baseline 2026-08-05 (peer agent exchange): 3 across 18 messages = 0.17/reply")

# Per-day, so a young dataset still shows a trend. The 8/02 rules are days old
# at the first review; week buckets would collapse the whole thing into one bar.
import datetime
by_day = {}
for r in rows:
    by_day.setdefault(
        datetime.datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d"), []).append(r)
if len(by_day) > 1:
    print("\nby day:")
    for day in sorted(by_day):
        b = by_day[day]
        w = [x.get("words", 0) for x in b]
        v = sum(1 for x in b if x.get("verbosity_rules"))
        mark = "rules OFF" if day in OFF_DAYS else f"verbosity-flagged={v}"
        print(f"  {day}  n={len(b):3d}  median={pct(w,50):3d}  "
              f"p90={pct(w,90):4d}  avg={sum(w)/len(w):5.0f}  {mark}")

# Week-over-week, so the review is a delta rather than a snapshot.
if days >= 14:
    print("\nby week (most recent first):")
    buckets = {}
    now = time.time()
    for r in rows:
        wk = int((now - r["ts"]) // (7 * 86400))
        buckets.setdefault(wk, []).append(r)
    for wk in sorted(buckets):
        b = buckets[wk]
        w = [x.get("words", 0) for x in b]
        v = sum(1 for x in b if x.get("verbosity_rules"))
        label = "this week" if wk == 0 else f"{wk+1} weeks ago"
        print(f"  {label:14s} n={len(b):3d}  median={pct(w,50):3d}  "
              f"p90={pct(w,90):4d}  verbosity-flagged={v}")
PY
