---
name: sentence-count
description: "Count words per sentence (20 instructions, 25 descriptions) and length caps before claiming text meets one. Use on every rule, submission or capped report."
---

# Sentence count

Never state that prose meets a per-sentence word cap without counting it (N-2026-10-19-026). Recount after every revision, and again for each new round: a fix to one sentence rewrites others (N-2026-10-21-331). Eyeballing is not a count (N-2026-10-12-051).

## Per-sentence cap

Feed the text through a quoted heredoc (`<<'EOF'`) or a file, never `echo`, into:

```bash
python3 -c 'import re,sys;t=re.sub(r"\n(?![ \t]*([-*#>]|\d+\.|\n))"," ",sys.stdin.read());[print(len(x.split()),x) for x in re.split(r"(?<=[.!?])\s+|\n+",t) if x.strip()]'
```

Quote the longest count against the cap ("longest 19 of 20"). A count within two words of the cap is re-read by hand, since abbreviations split short. Subtract backticked spans, which the cap exempts. Code, commands, paths and quoted output are not counted. a submission that repeats a defect a review just flagged is the worse miss (N-2026-10-26-088).

## Length cap

A stated cap ("under 250 words") is a hard limit. Run `wc -w` (or `wc -m` for characters) on the final text and send only at or under the cap. Over it, cut the lowest-value findings first, then headers and sub-bullets. Subagent briefs that give a cap carry it unchanged (N-2026-10-27-009).
