"""Process facts from /proc (Linux) or ps (macOS/fallback, stdlib only).
Every reader returns None or an empty value for a process that is gone; nothing
here raises on a vanished pid."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

PROC = Path("/proc")
try:
    _HZ = os.sysconf("SC_CLK_TCK")
except (ValueError, OSError, AttributeError):
    _HZ = 100

_SECRET_NAME = re.compile(r"(token|key|secret|passw|auth|credential)", re.I)
_TOKEN_SHAPE = re.compile(r"^(sk-|ghp_|gho_|xox|AKIA)|^[A-Za-z0-9_\-\.]{24,}$")
_PS_LINE_RE = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+"
    r"([A-Za-z]{3}\s+[A-Za-z]{3}\s+\d+\s+\d{2}:\d{2}:\d{2}\s+\d{4})(?:\s+(.*))?$"
)


def _use_proc() -> bool:
    return PROC.is_dir()


def _ps_table() -> dict[int, dict]:
    """Read process facts in one `ps` call for systems without /proc."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        r = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,pgid=,state=,lstart=,command="],
            env=env, capture_output=True, text=True, check=False,
        )
    except OSError:
        return {}
    if r.returncode != 0 or not r.stdout:
        return {}
    table: dict[int, dict] = {}
    for line in r.stdout.splitlines():
        m = _PS_LINE_RE.match(line)
        if not m:
            continue
        try:
            pid = int(m.group(1))
            pp = int(m.group(2))
            pg = int(m.group(3))
            state = m.group(4)[0]
            lstart_norm = " ".join(m.group(5).split())
            st = int(time.mktime(time.strptime(lstart_norm, "%a %b %d %H:%M:%S %Y")))
            cmd = (m.group(6) or "").strip()
        except (ValueError, IndexError, OverflowError):
            continue
        table[pid] = {
            "ppid": pp,
            "pgrp": pg,
            "state": state,
            "starttime": st,
            "cmd": cmd,
        }
    return table


def _stat_fields(pid):
    """Fields after the command name: [state, ppid, pgrp, session, ...] or None."""
    try:
        raw = (PROC / str(int(pid)) / "stat").read_text()
    except (OSError, ValueError):
        return None
    end = raw.rfind(")")
    if end < 0:
        return None
    return raw[end + 2:].split()


def proc_state(pid):
    """One of R S D T Z (others pass through); None when the pid is gone."""
    if not _use_proc():
        try:
            info = _ps_table().get(int(pid))
        except (TypeError, ValueError):
            return None
        return info["state"] if info else None
    f = _stat_fields(pid)
    return f[0] if f else None


def alive(pid):
    s = proc_state(pid)
    return s is not None and s != "Z"


def ppid(pid):
    if not _use_proc():
        try:
            info = _ps_table().get(int(pid))
        except (TypeError, ValueError):
            return None
        return info["ppid"] if info else None
    f = _stat_fields(pid)
    return int(f[1]) if f and len(f) > 1 else None


def pgrp(pid):
    if not _use_proc():
        try:
            info = _ps_table().get(int(pid))
        except (TypeError, ValueError):
            return None
        return info["pgrp"] if info else None
    f = _stat_fields(pid)
    return int(f[2]) if f and len(f) > 2 else None


def starttime(pid):
    """Start time: clock ticks since boot on Linux, epoch seconds via ps else None."""
    if not _use_proc():
        try:
            info = _ps_table().get(int(pid))
        except (TypeError, ValueError):
            return None
        return info["starttime"] if info else None
    f = _stat_fields(pid)
    try:
        return int(f[19]) if f else None
    except (IndexError, ValueError):
        return None


def age_s(pid):
    st = starttime(pid)
    if st is None:
        return None
    if not _use_proc():
        return max(time.time() - st, 0.0)
    try:
        up = float((PROC / "uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return max(up - st / _HZ, 0.0)


def redact_arg(arg: str) -> str:
    if "=" in arg:
        name, _, val = arg.partition("=")
        if val and (_SECRET_NAME.search(name) or _TOKEN_SHAPE.search(val)):
            return f"{name}=***"
        return arg
    if _TOKEN_SHAPE.search(arg) and re.search(r"\d", arg) and re.search(r"[A-Za-z]", arg):
        return "***"
    return arg


def _redact_cmdline(cmd: str, limit: int = 80) -> str:
    return " ".join(redact_arg(p) for p in cmd.split())[:limit]


def argv(pid, limit=80):
    """The command line, token-shaped arguments redacted, cut to `limit` chars."""
    if not _use_proc():
        try:
            info = _ps_table().get(int(pid))
        except (TypeError, ValueError):
            return ""
        return _redact_cmdline(info["cmd"], limit) if info else ""
    try:
        raw = (PROC / str(int(pid)) / "cmdline").read_bytes()
    except (OSError, ValueError):
        return ""
    parts = [p for p in raw.decode("utf-8", "replace").split("\0") if p]
    return " ".join(redact_arg(p) for p in parts)[:limit]


def environ(pid):
    if not _use_proc():
        return {}
    try:
        raw = (PROC / str(int(pid)) / "environ").read_bytes()
    except (OSError, ValueError):
        return {}
    out = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep:
            out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def all_pids():
    if not _use_proc():
        return sorted(_ps_table().keys())
    try:
        return [int(n) for n in os.listdir(PROC) if n.isdigit()]
    except OSError:
        return []


def _children_map():
    kids = {}
    if not _use_proc():
        for p, info in _ps_table().items():
            kids.setdefault(info["ppid"], []).append(p)
        return kids
    for p in all_pids():
        pp = ppid(p)
        if pp is not None:
            kids.setdefault(pp, []).append(p)
    return kids


def children(pid):
    """Direct children: [{"pid", "argv", "age_s", "starttime"}]."""
    if not _use_proc():
        table = _ps_table()
        now = time.time()
        kids = [p for p, info in table.items() if info["ppid"] == int(pid)]
        return [
            {
                "pid": c,
                "argv": _redact_cmdline(table[c]["cmd"]),
                "age_s": max(now - table[c]["starttime"], 0.0),
                "starttime": table[c]["starttime"],
            }
            for c in sorted(kids)
        ]
    return [{"pid": c, "argv": argv(c), "age_s": age_s(c), "starttime": starttime(c)}
            for c in sorted(_children_map().get(int(pid), []))]


def walk_tree(pid):
    """Every descendant pid of `pid` (not `pid` itself), breadth first."""
    kids = _children_map()
    out, queue = [], list(kids.get(int(pid), []))
    seen = {int(pid)}
    while queue:
        p = queue.pop(0)
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
        queue.extend(kids.get(p, []))
    return out
