#!/bin/bash
# Extract an agent's behavioral patterns from PATTERNS.md, capped.
#
# Usage: extract-patterns.sh <agent-name>
#
# Outputs the agent's own section plus the Cross-Agent section of PATTERNS.md,
# pasted into the first prompt of every build, task, Herald task, Argus and
# Mnemosyne job (invoke-build.sh, invoke-task.sh, invoke-herald-task.sh,
# invoke-argus.sh, invoke-euclid.sh, invoke-mnemosyne.sh). Single source of
# truth: no copies, no caching. PATTERNS.md itself is untouched; only this
# injected view is capped.
#
# Why capped (review 2026-09-23, item #13 / appendix A3): uncapped, the
# `amos` extract was 278,582 characters (about 70k tokens) and nearly doubled
# in five weeks. Because it is part of the first prompt, every turn of every
# build re-read it. Now, per section:
#   - deprecated or struck-through (~~) patterns are dropped;
#   - patterns that lead with a retired agent (RETIRED below) are dropped;
#   - Cross-Agent keeps only confidence >= 0.8;
#   - each pattern keeps its rule text (the first line, cut at a sentence
#     boundary near PATTERN_MAX_CHARS) and loses its Evidence line, which is
#     Mnemosyne's audit trail, not an instruction;
#   - patterns are ranked by score = confidence * status weight *
#     (1 + ln(1 + reinforcements)) and emitted until the budget is spent.
# Budget: PATTERNS_MAX_CHARS (default 32000 characters, about 8k tokens), of
# which the agent's own section may use up to 55% and Cross-Agent the rest.
# Called for a retired agent, it prints nothing.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

PATTERNS_FILE="${PATTERNS_FILE:-$KARAKOS_HOME/agents/mnemosyne/PATTERNS.md}"

AGENT="${1:-}"
if [ -z "$AGENT" ]; then
    echo "Usage: extract-patterns.sh <agent-name>" >&2
    exit 1
fi

if [ ! -f "$PATTERNS_FILE" ]; then
    exit 0  # No patterns file yet — not an error
fi

SECOND_INFO="$(python3 -c 'import sys, json; sys.path.insert(0, sys.argv[1]); import principals; ids = principals.principal_discord_ids(); m = principals.principal_for(ids[1]); print(m["account"] + "\t" + m["display"].split()[0])' "$KARAKOS_CORE/lib" 2>/dev/null || printf '\tthe second principal\n')"
SECOND_ACCOUNT="${SECOND_INFO%%$'\t'*}"
SECOND_NAME="${SECOND_INFO#*$'\t'}"
exec python3 - "$AGENT" "$PATTERNS_FILE" "$SECOND_NAME" "$SECOND_ACCOUNT" <<'PY'
import math
import os
import re
import sys

agent, path = sys.argv[1], sys.argv[2]
second_name = sys.argv[3] if len(sys.argv) > 3 else "the second principal"
second_account = sys.argv[4] if len(sys.argv) > 4 else ""
MAX_CHARS = int(os.environ.get("PATTERNS_MAX_CHARS", "32000"))
PATTERN_MAX_CHARS = int(os.environ.get("PATTERN_MAX_CHARS", "1100"))
AGENT_SHARE = 0.55
CROSS_MIN_CONFIDENCE = 0.8
# Retired or dormant agents (Pandora decommissioned 2026-09-21; Euclid has no
# cron and no episodes). Their sections are never injected, and a pattern
# whose rule opens by naming one is history, not guidance.
RETIRED = ("kothar", "chiron", "ninkasi", "daimon", "savras", "pandora",
           "nakir", "euclid")
STATUS_WEIGHT = {"established": 1.0, "promoted": 1.0, "candidate": 0.7}

if agent.lower() in RETIRED:
    sys.exit(0)

title = agent[:1].upper() + agent[1:]
text = open(path, encoding="utf-8").read()


def section(name):
    """Body of `## <name>` (heading may carry an *(annotation)*) up to the next `## `."""
    m = re.search(r"^## " + re.escape(name) + r"(?:\s+\*\(.*\)\*)?\s*$", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def entries(body):
    """Yield the first line of each top-level `- ` bullet."""
    for line in body.splitlines():
        if line.startswith("- "):
            yield line[2:].strip()


def parse(rule):
    low = rule.lower()
    if rule.startswith("~~") or re.search(r"\((deprecated|dormant)\b", low) \
            or "**deprecated" in low:
        return None
    lead = re.sub(r"[*_`~]", "", rule[:160]).lower()
    if any(re.search(r"\b" + r + r"\b", lead) for r in RETIRED):
        return None
    status_m = re.search(r"\((established|promoted|candidate)\b", low)
    status = status_m.group(1) if status_m else "candidate"
    conf_m = re.search(r"confidence (\d(?:\.\d+)?)", low)
    conf = float(conf_m.group(1)) if conf_m else 0.6
    reinf_m = re.search(r"reinforced (\d+)x", low)
    reinf = int(reinf_m.group(1)) if reinf_m else 0
    score = conf * STATUS_WEIGHT.get(status, 0.7) * (1 + math.log1p(reinf))
    return score, conf, shorten(rule)


def shorten(rule):
    if len(rule) <= PATTERN_MAX_CHARS:
        return rule
    # Keep the trailing metadata "[domain] (status ...)" if it is at the end.
    tail_m = re.search(r"\s(\[[^\]]+\]\s*\([^)]*\))\s*$", rule)
    tail = tail_m.group(1) if tail_m else ""
    head = rule[: PATTERN_MAX_CHARS]
    cut = max(head.rfind(". "), head.rfind(".** "), head.rfind("? "))
    if cut > PATTERN_MAX_CHARS // 3:
        head = head[: cut + 1]
    return (head.rstrip() + " … " + tail).rstrip()


def pick(body, budget, min_conf=0.0):
    ranked = [p for p in (parse(r) for r in entries(body)) if p and p[1] >= min_conf]
    ranked.sort(key=lambda p: p[0], reverse=True)
    out, used = [], 0
    for _, _, rule in ranked:
        item = "- " + rule
        if used + len(item) + 1 > budget:
            continue
        out.append(item)
        used += len(item) + 1
    return out, used


own_name = f"{second_name}'s Agent" if second_account and agent.lower() == second_account.lower() else title
own, used = pick(section(own_name), int(MAX_CHARS * AGENT_SHARE))
cross, _ = pick(section("Cross-Agent"), MAX_CHARS - used, CROSS_MIN_CONFIDENCE)

if not own and not cross:
    sys.exit(0)

print("# Behavioral Patterns (from Mnemosyne)")
print()
print("Highest-scoring active patterns only; full text and evidence are in "
      "agents/mnemosyne/PATTERNS.md.")
if own:
    print()
    print(f"## {own_name}")
    print("\n".join(own))
if cross:
    print()
    print("## Cross-Agent")
    print("\n".join(cross))
PY
