#!/usr/bin/env python3
"""transcript-at.py: show the tool calls around one point in a Claude Code transcript.

A NIENNA item links its evidence as `<transcript>.jsonl#<message uuid>`, and the
nienna-items skill says to read those lines and a few after before acting. Done
by hand that is a throwaway python loop every time. This prints a compact window
instead, one line per event:

    transcript-at.py '~/.claude/projects/.../x.jsonl#5a4896f6-...'
    transcript-at.py x.jsonl --grep 'pr edit' --after 6

  U   user text            A   assistant text
  T   tool call (Bash shows the command; other tools their input as JSON)
  R   tool result

A path missing on this host is read from the Pi over ssh (Herald's transcripts
live there). Every value from ~/.karakos/secrets and the workspace .env is
replaced with <redacted:NAME> before printing, so reading a transcript where a
key was pasted does not paste it again (N-2026-12-03-159, -173).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

WS = Path(os.path.abspath(__file__)).parent.parent
if WS.name == "core":  # the real file is core/bin/; the workspace is one level further up
    WS = WS.parent
HOOK = WS / "projects" / "pty-supervisor" / "hooks" / "block_inline_secret.py"
ENV_FILE = Path(os.environ.get("TRANSCRIPT_AT_ENV") or WS / ".env")


def _secret_module():
    spec = importlib.util.spec_from_file_location("block_inline_secret", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def secret_map() -> list[tuple[str, str]]:
    """(value, name) pairs, longest value first so a prefix never masks a longer key."""
    pairs: list[tuple[str, str]] = []
    try:
        mod = _secret_module()
    except (OSError, ImportError, AttributeError):
        print("transcript-at: secret matcher unavailable; refusing to print unredacted", file=sys.stderr)
        sys.exit(2)
    for name, vals in mod.secret_values().items():
        pairs += [(v, name) for v in vals]
    try:
        for line in ENV_FILE.read_text(errors="ignore").splitlines():
            m = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", line.strip())
            if m:
                v = m.group(2).strip().strip("'\"")
                if mod.looks_secret(v):
                    pairs.append((v, m.group(1)))
    except OSError:
        pass
    return sorted(set(pairs), key=lambda p: -len(p[0]))


def redact(text: str, secrets: list[tuple[str, str]]) -> str:
    for value, name in secrets:
        if value in text:
            text = text.replace(value, f"<redacted:{name}>")
    return text


def read_lines(path: str) -> list[str]:
    p = Path(os.path.expanduser(path))
    if p.is_file():
        return p.read_text(errors="replace").splitlines()
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "pi",
                        "cat " + shlex.quote(path)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        print(f"transcript-at: {path} is not on this host and the Pi read failed: "
              f"{r.stderr.strip()[:200]}", file=sys.stderr)
        sys.exit(1)
    return r.stdout.splitlines()


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def events(lines: list[str]) -> list[dict]:
    out = []
    for raw in lines:
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        kind = d.get("type")
        if kind not in ("user", "assistant"):
            continue
        base = {"uuid": d.get("uuid", ""), "ts": str(d.get("timestamp", ""))[:19]}
        content = (d.get("message") or {}).get("content")
        if isinstance(content, str):
            out.append({**base, "tag": "U" if kind == "user" else "A", "text": content})
            continue
        for b in content or []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text":
                out.append({**base, "tag": "U" if kind == "user" else "A", "text": b.get("text", "")})
            elif t == "tool_use":
                inp = b.get("input") or {}
                body = inp.get("command") if b.get("name") == "Bash" and "command" in inp \
                    else json.dumps(inp, ensure_ascii=False)
                out.append({**base, "tag": "T", "text": f"{b.get('name')}: {body}"})
            elif t == "tool_result":
                out.append({**base, "tag": "R", "text": _result_text(b.get("content"))})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("link", help="<transcript>.jsonl[#<uuid>], as a NIENNA item links it")
    ap.add_argument("--grep", help="regex; centre on the first event matching it (instead of #uuid)")
    ap.add_argument("--before", type=int, default=3)
    ap.add_argument("--after", type=int, default=8)
    ap.add_argument("--width", type=int, default=400, help="max characters per event line")
    a = ap.parse_args(argv)

    path, _, uuid = a.link.partition("#")
    evs = events(read_lines(path))
    if not evs:
        print("transcript-at: no user or assistant events in that file", file=sys.stderr)
        return 1
    if uuid:
        idx = next((i for i, e in enumerate(evs) if e["uuid"] == uuid), None)
        if idx is None:
            print(f"transcript-at: uuid {uuid} not found among {len(evs)} events", file=sys.stderr)
            return 1
    elif a.grep:
        rx = re.compile(a.grep)
        idx = next((i for i, e in enumerate(evs) if rx.search(e["text"])), None)
        if idx is None:
            print(f"transcript-at: nothing matches {a.grep!r}", file=sys.stderr)
            return 1
    else:
        idx = len(evs) - 1
    secrets = secret_map()
    for i in range(max(0, idx - a.before), min(len(evs), idx + a.after + 1)):
        e = evs[i]
        text = redact(e["text"], secrets).replace("\n", " ⏎ ")
        if len(text) > a.width:
            text = text[: a.width - 1] + "…"
        mark = ">>" if i == idx else "  "
        print(f"{mark} {e['ts']} {e['tag']}  {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
