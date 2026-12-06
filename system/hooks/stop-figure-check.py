#!/usr/bin/env python3
"""stop-figure-check.py — Stop hook: a sourced range or rate keeps its source's digits.

An agent reads "$550k to $780k" or "1.45%" in a tool result and then writes
"$550k to $800k" or "roughly 1.5%" in the reply. A prose rule did not hold, so
this blocks ONCE per turn when the final reply has a figure that drifts from the
digits in this turn's tool results.

Reply figures (prose only; code, inline code and URLs stripped):
  - money ranges: "$A to/-/en dash $B", with k/K/m/M/million suffixes, normalised;
  - percentages, with an optional hedge (roughly/about/around/approximately/~).
Source figures: every number (same normalisation) in the current turn's
tool_result blocks, from the last real user message to the end.

A reply figure is flagged only when the turn has tool results and:
  - a range endpoint is absent from the source numbers while a source number lies
    within 10% of it (800k vs 780k); or
  - a percentage P with N decimals is absent from the source numbers while a
    source percentage with MORE decimals rounds (half up) to P (1.5% vs 1.45%).
Skipped when the sentence labels the figure as the reply's own (my, our,
planning, assume*, round*, estimate*). Replies under 8 words are skipped.

Markers: state/stop-figure-check/. Fails open on anything unexpected.
FIGURE_CHECK_OFF=1 disables it. Tests: tests/test_stop_figure_check.py.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-figure-check"
MIN_WORDS = 8
TOLERANCE = 0.10


# ---------------------------------------------------------------- patterns

_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SUF = r"(?:\s?(?:million|billion|thousand|[kKmMbB])(?![A-Za-z]))?"
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}

# any number in a tool result, with an optional leading $ and a magnitude suffix
_SRC_NUM = re.compile(rf"(?<![\w.])(\$?)\s?({_NUM})({_SUF})")
_SRC_PCT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?(?:%|percent\b)", re.I)
_RANGE = re.compile(
    rf"(?<![\w.])\$\s?({_NUM})({_SUF})\s*(?:to|through|-|–|—)\s*(\$?)\s?({_NUM})({_SUF})",
    re.I)
_RATE = re.compile(
    r"(?<![\w.])(?:(?:roughly|about|around|approximately|~)\s*)?(\d+(?:\.\d+)?)\s?%", re.I)
_OWN = re.compile(r"\b(?:my|our|planning|assum\w*|round\w*|estimate\w*)\b", re.I)
_TERM = re.compile(r"[.!?](?=\s|$)|\n")


def _mult(suffix: str) -> float:
    return _MULT.get((suffix or "").strip().lower(), 1.0)


def _value(num: str, suffix: str) -> float:
    return float(num.replace(",", "")) * _mult(suffix)


def _dec(num: str) -> Decimal:
    return Decimal(num.replace(",", ""))


def _decimals(num: str) -> int:
    return len(num.split(".", 1)[1]) if "." in num else 0


def _sentence(text: str, start: int, end: int) -> str:
    left = text.rfind("\n", 0, start) + 1
    for m in re.finditer(r"[.!?](?=\s)", text[left:start]):
        left = left + m.end()
    m = _TERM.search(text, end)
    right = m.start() if m else len(text)
    return text[left:right]


def _own_labelled(text: str, start: int, end: int) -> bool:
    return bool(_OWN.search(_sentence(text, start, end)))


# ---------------------------------------------------------------- source figures

class Source:
    """Numbers found in the turn's tool results."""

    def __init__(self, text: str):
        self.numbers: list[tuple[float, str]] = []   # (normalised value, text as written)
        self.plain: set[Decimal] = set()              # numeric parts, no suffix applied
        self.percents: list[tuple[Decimal, int, str]] = []  # (value, decimals, text)
        for m in _SRC_NUM.finditer(text):
            dollar, num, suf = m.group(1), m.group(2), m.group(3)
            self.numbers.append((_value(num, suf), (dollar + num + suf).strip()))
            self.plain.add(_dec(num))
        for m in _SRC_PCT.finditer(text):
            num = m.group(1)
            self.percents.append((_dec(num), _decimals(num), m.group(0).strip()))

    def has_value(self, v: float) -> bool:
        return any(math.isclose(v, s, rel_tol=1e-9) for s, _ in self.numbers)

    def near(self, v: float) -> str | None:
        """Text of the closest source number within TOLERANCE of v, or None."""
        best = None
        for s, txt in self.numbers:
            if s and s != v and abs(s - v) <= TOLERANCE * abs(v):
                if best is None or abs(s - v) < best[0]:
                    best = (abs(s - v), txt)
        return best[1] if best else None


def _tool_result_text(events: list[dict]) -> str:
    """Text of every tool_result block from the last real user message on."""
    start = 0
    for i, ev in enumerate(events):
        if stopturn.is_real_user(ev):
            start = i
    parts: list[str] = []
    for ev in events[start:]:
        if ev.get("type") != "user":
            continue
        content = (ev.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            c = b.get("content")
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                parts.extend(x.get("text", "") for x in c
                             if isinstance(x, dict) and isinstance(x.get("text"), str))
    return "\n".join(parts)


# ---------------------------------------------------------------- detection

def find_drift(reply: str, source_text: str) -> tuple[str, str] | None:
    """(reply figure, source figure) for the first drifted figure, or None."""
    if not source_text.strip():
        return None
    text = stopturn.prose_only(reply or "")
    if len(stopturn.WORD.findall(text)) < MIN_WORDS:
        return None
    src = Source(source_text)

    for m in _RANGE.finditer(text):
        a_num, a_suf, b_dollar, b_num, b_suf = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        if not a_suf.strip() and b_suf.strip() and not b_dollar:
            a_suf = b_suf  # "$550-800k": the suffix is shared
        if _own_labelled(text, m.start(), m.end()):
            continue
        for v in (_value(a_num, a_suf), _value(b_num, b_suf)):
            if src.has_value(v):
                continue
            near = src.near(v)
            if near:
                return re.sub(r"\s+", " ", m.group(0)).strip(), near

    for m in _RATE.finditer(text):
        num = m.group(1)
        p, n = _dec(num), _decimals(num)
        if p in src.plain or _own_labelled(text, m.start(), m.end()):
            continue
        q = Decimal(1).scaleb(-n)
        for sv, sn, stxt in src.percents:
            if sn > n and sv.quantize(q, rounding=ROUND_HALF_UP) == p:
                return re.sub(r"\s+", " ", m.group(0)).strip(), stxt
    return None


# ---------------------------------------------------------------- hook main

def build_reason(reply_fig: str, source_fig: str) -> str:
    return (
        f'figure check: the reply says "{reply_fig}" but this turn\'s tool results say '
        f'"{source_fig}". Use the source\'s exact digits, or label yours as your own number '
        "and keep the sourced figure beside it. If the earlier message already went out "
        "wrong, say so in one line."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("FIGURE_CHECK_OFF") == "1" or not isinstance(payload, dict):
            return 0
        tp = payload.get("transcript_path") or ""
        reply, _user, turn_key = stopturn.read_turn(tp)
        if not reply:
            return 0
        source_text = _tool_result_text(stopturn.read_events(Path(tp)))
        drift = find_drift(reply, source_text)
        if not drift:
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        print(stopturn.block(build_reason(*drift)))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
