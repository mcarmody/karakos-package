"""The protected-path list (config/council-protected-paths.txt) and its matcher.

The council commit gate that once enforced this list is retired. What still reads the list:
`bin/core-move.py` and `bin/core-manifest.py` (a protected path is deferred, never moved),
`lib/autonomy_gate.py` (a protected path in a standing-work item) and
`projects/pty-supervisor/hooks/block_model_routing.py` (a protected-path build runs on Sonnet).

Pattern syntax is the gitignore-flavoured glob described at the top of the list file.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

CONFIG_REL = "config/council-protected-paths.txt"


def _component_regex(comp: str) -> str:
    out, i = [], 0
    while i < len(comp):
        c = comp[i]
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = comp.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = comp[i + 1:j].replace("\\", "\\\\")
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def compile_pattern(pat: str) -> re.Pattern:
    """gitignore-flavoured glob -> regex over a repo-relative path."""
    dir_only = pat.endswith("/")
    body = pat.strip("/")
    anchored = pat.startswith("/") or "/" in body
    parts = body.split("/")
    rx = ""
    for idx, comp in enumerate(parts):
        last = idx == len(parts) - 1
        if comp == "**":
            rx += "(?:[^/]+/)*" if not last else ".*"
        else:
            rx += _component_regex(comp) + ("" if last else "/")
    if not anchored:
        rx = "(?:.*/)?" + rx
    rx += "/.*" if dir_only else ""
    return re.compile(rf"\A{rx}\Z", re.S)


def parse_patterns(text: str) -> list[tuple[str, re.Pattern]]:
    pats = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pats.append((line, compile_pattern(line)))
    return pats


def matched_pattern(path: str, patterns) -> str | None:
    for raw, rx in patterns:
        if rx.match(path):
            return raw
    return None


def head_config(root) -> str | None:
    """The list as committed at HEAD of the repo at `root`, else the working copy, else None."""
    r = subprocess.run(["git", "show", f"HEAD:{CONFIG_REL}"], cwd=root, capture_output=True)
    if r.returncode == 0:
        return r.stdout.decode("utf-8", "replace")
    try:
        return (Path(root) / CONFIG_REL).read_text()
    except OSError:
        return None


def protected_flags(root, paths: list) -> dict:
    """path -> True if the list at HEAD marks it protected. An unreadable list is an error."""
    if not paths:
        return {}
    text = head_config(root)
    if text is None:
        raise SystemExit(f"protected-paths: cannot read {CONFIG_REL} in {root}")
    pats = parse_patterns(text)
    return {p: matched_pattern(p, pats) is not None for p in paths}
