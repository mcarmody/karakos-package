#!/usr/bin/env python3
"""stop-record-claim.py — Stop hook: a record claim needs a write in the same turn.

When the final reply says something was recorded ("has been noted in both
personnel files", "I've logged it in the journal", "noted it in the ledger")
but no tool call in the current turn could have written it down, this blocks
ONCE per turn and asks the agent to make the write now or retract the claim.

Triggers are completed-form claims only. Future, conditional and negated
phrasing ("I'll note", "will be noted", "not been noted", "hasn't been
logged") is skipped by a guard on the four words before the match. Code,
inline code, URLs and Discord mentions are stripped first
(stopturn.prose_only).

The turn is exempt when it holds a tool call that could have written: Write,
Edit, NotebookEdit; an mcp__* tool whose name contains memory, taskboard,
vault, workspace, graph, shared_lists, mazarbul, google_docs, github
or build_queue (unless its action is a read such as recall/search/get/list, or
a GitHub tool named get_/search_/list_); or a Bash command with >>, tee,
sed -i, git commit, standing-work-add, a bin/ script whose name contains
memory, journal or append, or gh issue/pr create/comment/edit. The exemption
is by mention, not result: a failed write still exempts. This is a nudge,
not an enforcement boundary.

Markers: state/stop-record-claim/. Fails open on anything unexpected.
RECORD_CLAIM_OFF=1 disables it.
Tests: tests/test_stop_record_claim.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-record-claim"

# ---------------------------------------------------------------- detection

_OBJ = r"(?:it|this|that|them|these|those|the\s+\w+)"
_DET = r"(?:both|the|your|our|his|her|my|a)"
_LOGIN = r"(?!(?<=logged\s)(?:in|on)\s+(?:to|as)\b)"  # "logged in to the server" is a login
_CLAIMS = [
    # "to" only before a determiner: "been filed to the records" is a claim,
    # "been noted to Mike" is reported speech.
    re.compile(r"\b(?:(?:has|have|had)\s+)?been\s+(?:noted|recorded|logged|filed|documented|written\s+down|added)\s+"
               + _LOGIN + r"(?:in|on|to\s+" + _DET + r")\b", re.I),
    # Needs a place after the verb: "I've logged it in the journal" is a record claim,
    # "I noted the build failed" is an observation. "logged" needs an object, so
    # "I logged in to the server" is not a claim.
    # Without an object, "to" is speech ("I noted to Mike"), so only in/into/on count.
    re.compile(r"\bI(?:'ve|’ve|\s+have)?\s+(?:(?:noted|recorded|logged|filed|documented|written)\s+"
               + _OBJ + r"\s+(?:in|into|to|on)|(?:noted|recorded|filed|documented|written)\s+(?:in|into|on))\b",
               re.I),
    # A determiner right after the preposition: "noted it in the ledger", but not
    # "noted to Mike that the log file was fine".
    re.compile(r"\b(?:noted|logged|recorded)\s+(?:it\s+)?(?:in|to)\s+" + _DET
               + r"\s+[\w -]{0,30}?(?:file|files|log|notes|record|records|ledger|journal)\b", re.I),
]
_GUARD = re.compile(
    r"(?:\b(?:will|not|never|nothing|no|once|when|if|until|should|would|cannot|nor)\b"
    r"|'ll\b|’ll\b|n't\b|n’t\b|\bto\s+be\b|\bgoing\s+to\b)", re.I)


def _guarded(text: str, start: int) -> bool:
    words = stopturn.WORD.findall(text[max(0, start - 80):start])[-4:]
    return bool(_GUARD.search(" ".join(words)))


def find_claim(reply: str) -> str | None:
    """First completed-form record claim in the reply's prose, as a phrase
    (match plus up to three following words), or None."""
    text = stopturn.prose_only(reply)
    best = None
    for rx in _CLAIMS:
        for m in rx.finditer(text):
            if _guarded(text, m.start()):
                continue
            if best is None or m.start() < best.start():
                best = m
            break
    if best is None:
        return None
    tail = stopturn.WORD.findall(text[best.end():best.end() + 60])[:3]
    return " ".join([best.group(0)] + tail).strip()


# ------------------------------------------------------------------ tools

_WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
_MCP_WRITE = re.compile(r"memory|taskboard|vault|workspace|graph|shared_lists|mazarbul|"
                        r"google_docs|github|build_queue", re.I)
# Write-shaped commands, not bare words: "echo memory" is not a write, but
# bin/memory-write.py or bin/journal-append.sh is.
_WRITE_CMD = re.compile(r"(?<!['\"])>>\s*(?!/dev/null\b)[\w~/$.\"'-]|\btee\s|sed -i|git commit|standing-work-add|"
                        r"\bbin/\S*(?:memory|journal|append)\S*|"
                        r"\bgh\s+(?:issue|pr)\s+(?:create|comment|edit)", re.I)


def turn_tools(transcript_path) -> list[tuple[str, dict]]:
    """Tool calls (name, input) from the last real user message to the end."""
    try:
        path = Path(transcript_path)
        if not str(transcript_path) or not path.is_file():
            return []
        events = stopturn.read_events(path)
    except OSError:
        return []
    start = 0
    for i, ev in enumerate(events):
        if stopturn.is_real_user(ev):
            start = i
    tools: list[tuple[str, dict]] = []
    for ev in events[start:]:
        if ev.get("type") != "assistant":
            continue
        content = (ev.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                inp = b.get("input")
                tools.append((str(b.get("name") or ""), inp if isinstance(inp, dict) else {}))
    return tools


# Read-only actions of the MCP tools, and read-shaped GitHub tool names:
# a lookup in the turn is not a write.
_READ_ACTIONS = {"recall", "search", "get", "list", "read", "query", "status", "stats",
                 "events", "history", "find", "view", "show",
                 # the package tools' own lookups (mcp/tools-server.py)
                 "recent", "facts", "agents", "config", "pull"}
_GITHUB_WRITE = re.compile(r"write|create|update|add_|push|merge|comment|delete", re.I)
_NAME_WRITE = re.compile(r"write|store|add|update|create|append|set|put|save|delete|edit", re.I)


def _mcp_is_write(name: str, inp: dict) -> bool:
    if not _MCP_WRITE.search(name):
        return False
    if "github" in name.lower():
        return bool(_GITHUB_WRITE.search(name.rsplit("__", 1)[-1]))
    action = str(inp.get("action") or "").strip().lower()
    if not action:
        # No action key: judge by the tool's own name (memory_store is a write,
        # a bare memory call with no action is not).
        return bool(_NAME_WRITE.search(name.rsplit("__", 1)[-1]))
    return action not in _READ_ACTIONS


def turn_has_write_action(tools: list[tuple[str, dict]]) -> bool:
    for name, inp in tools:
        if name in _WRITE_TOOLS:
            return True
        if name.startswith("mcp__") and _mcp_is_write(name, inp if isinstance(inp, dict) else {}):
            return True
        if name == "Bash" and _WRITE_CMD.search(str(inp.get("command") or "")):
            return True
    return False


# ---------------------------------------------------------------- hook main

def build_reason(phrase: str) -> str:
    return (f'record claim: the reply says "{phrase}" but nothing this turn wrote it down. '
            "Either make the write now, or retract the claim (say plainly that nothing was recorded).")


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("RECORD_CLAIM_OFF") == "1" or not isinstance(payload, dict):
            return 0
        tp = payload.get("transcript_path") or ""
        reply, _user, turn_key = stopturn.read_turn(tp)
        if not reply:
            return 0
        phrase = find_claim(reply)
        if not phrase:
            return 0
        if turn_has_write_action(turn_tools(tp)):
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        print(stopturn.block(build_reason(phrase)))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
