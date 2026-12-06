#!/usr/bin/env python3
"""stop-count-check.py — Stop hook: a count claim matches the list printed beside it.

Agents write "four claims checked" and then print five items, "three changes"
and then list one, "12 rows closed" and then list eleven. A prose rule did not
hold, so this blocks ONCE per turn when the final reply has a count claim whose
number differs from the length of the list directly after it, and hands the
agent the mismatch.

A count claim is a non-list line with a number (digits 1-99 or one..twenty)
followed within 0-3 words by a plural-looking noun, directly followed (one
blank line allowed) by a list. The list is the run of list lines at the first
item's indent; deeper list lines are sub-items and deeper non-list lines are
continuations. Lines with "N of M", "at least", "top", "first", "last", "e.g.",
"only the" are skipped, as are quoted lines (">"). A list that resumes after a
blank line is ambiguous and skipped.

Code fences, inline code and URLs are stripped first (stopturn.prose_only).
Replies under 8 words are skipped. Markers: state/stop-count-check/. Fails open
on anything unexpected. COUNT_CHECK_OFF=1 disables it.
Tests: tests/test_stop_count_check.py.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-count-check"
MIN_WORDS = 8

# ---------------------------------------------------------------- detection

_NUM_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()) if i}
_WORD = stopturn.WORD
_LIST = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+\S")
_BULLET_STAR = re.compile(r"(?m)^(\s*)\* ")
_SKIP = re.compile(r"\bat least\b|\btop\b|\bfirst\b|\blast\b|e\.g\.|\bonly the\b"
                   r"|\b\d+\s+of\s+\d+\b", re.I)
_NOT_PLURAL = {
    "this", "its", "his", "is", "was", "has", "does", "goes", "yes", "plus",
    "always", "perhaps", "thus", "across", "unless", "less", "ours", "yours",
    "hers", "us", "as", "whose", "besides", "minus", "sometimes", "towards",
    "afterwards", "news", "status", "process", "analysis", "basis", "series",
    "species", "means", "thanks", "lots", "gas", "bus",
}


def _num(word: str) -> int | None:
    if word.isdigit():
        n = int(word)
        return n if 1 <= n <= 99 and len(word) <= 2 else None
    return _NUM_WORDS.get(word.lower())


def _plural(word: str) -> bool:
    w = word.lower()
    return (len(w) >= 3 and "'" not in w and "’" not in w and w.endswith("s")
            and not w.endswith(("ss", "us", "is")) and w not in _NOT_PLURAL)


def _count_in_line(line: str) -> int | None:
    """The claimed count in a non-list line, or None."""
    if _SKIP.search(line):
        return None
    words = _WORD.findall(line)
    for i, w in enumerate(words):
        n = _num(w)
        if n is None:
            continue
        if w.lower() == "one" and i + 1 < len(words) and words[i + 1].lower() == "of":
            continue  # "one of these ..." is a pronoun, not a count
        for j in range(i + 1, min(i + 5, len(words))):  # 0-3 words between
            if _num(words[j]) is not None:
                break  # an intervening number means this is not the count
            if _plural(words[j]):
                return n
    return None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_list(line: str) -> bool:
    return bool(_LIST.match(line))


def _list_after(lines: list[str], i: int) -> tuple[int, bool]:
    """(length of the list right after line i, ambiguous?). Ambiguous means the
    list may continue after a blank line, so the count cannot be trusted."""
    j = i + 1
    if j < len(lines) and not lines[j].strip():
        j += 1  # one blank line allowed before the list
    if j >= len(lines) or not _is_list(lines[j]):
        return 0, False
    base = _indent(lines[j])
    k = 0
    while j < len(lines):
        line = lines[j]
        if not line.strip():
            break
        ind = _indent(line)
        if _is_list(line):
            if ind == base:
                k += 1
            elif ind < base:
                break
            # deeper list lines are sub-items: not counted, run continues
        elif ind <= base:
            break  # a paragraph at the list's indent ends the list
        # a deeper non-list line is a continuation of the item
        j += 1
    ambiguous = (j + 1 < len(lines) and not lines[j].strip()
                 and _is_list(lines[j + 1]) and _indent(lines[j + 1]) == base)
    return k, ambiguous


def _clip(text: str, limit: int = 140) -> str:
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def find_count_claim(reply: str) -> str | None:
    """Description of the first count claim whose number differs from its list, or None."""
    # prose_only blanks "*", which would erase "* " bullets: rewrite them first
    text = stopturn.prose_only(_BULLET_STAR.sub(r"\1- ", reply or ""))
    if len(_WORD.findall(text)) < MIN_WORDS:
        return None
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not line.strip() or _is_list(line) or line.lstrip().startswith(">"):
            continue
        n = _count_in_line(line)
        if n is None:
            continue
        k, ambiguous = _list_after(lines, i)
        # k == 0 means no list follows (a trailing ":" alone is not enough)
        if ambiguous or k == 0:
            continue
        if n != k:
            claim = _clip(re.sub(r"\s+", " ", line).strip().rstrip(":").strip())
            return (f'line says "{claim}" but the list below it has {k} '
                    f'{"item" if k == 1 else "items"}')
    return None


# ---------------------------------------------------------------- hook main

def build_reason(desc: str) -> str:
    return (
        f"count check: {desc}. Recount from the list you printed: write the list first, "
        "then count it, and fix the number or the list so they agree (or give no number). "
        "Then send."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("COUNT_CHECK_OFF") == "1" or not isinstance(payload, dict):
            return 0
        tp = payload.get("transcript_path") or ""
        reply, _user, turn_key = stopturn.read_turn(tp)
        if not reply:
            return 0
        desc = find_count_claim(reply)
        if not desc:
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        print(stopturn.block(build_reason(desc)))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
