"""lkgc.py — last-known-good-config gate for the ``*.known-good`` files.

Why: agents/argus/reports/2026-08-29-agent-infrastructure-hardening.md §3.
The ``config/*.known-good`` files (crontab, claude-settings JSON, logrotate)
were a manual-comparison convention: whoever edited one was trusted to have
checked it. This module turns that into a gate — parse, validate, then
atomically swap — so a broken candidate can never become the known-good copy.

Convention:
  - ``<name>.known-good[.ext]``            the authoritative file (unchanged here)
  - ``<name>.known-good[.ext].candidate``  a proposed replacement

Write the candidate next to the known-good file. ``bin/file-monitor.py``
(the household's ONE watcher — do not add another) sees it, runs the
per-type validator, and on pass ``os.replace()``s it over the known-good
file. On fail the known-good file is not touched, the candidate is left in
place for the author to fix, and one JSON line goes to
``data/config-rejections.jsonl``. ``bin/lkgc-validate.py`` runs the same
validators on demand.

Validators (each returns None on pass, an error string on fail):
  json      json.load + per-file required-key assertions (JSON_REQUIRED)
  crontab   pure-Python dry-parse of every line with vixie-cron's grammar.
            NOT ``crontab -n``: probed 2026-09-04 on the Pi's cron 3.0pl1,
            it reports "successfully checked" for a 4-field line and for
            minute 61. ``-T`` does not exist in this cron at all.
  logrotate ``logrotate -d`` against a scratch state file. Exit code alone
            is not a gate either (probed: an unknown directive and an
            unclosed brace both exit 0), so any ``error:``/``warning:``
            line logrotate prints about the file fails it, and the braces
            are balance-checked in Python first.

Usage (sys.path.insert(0, str(WORKSPACE / "bin" / "lib")) first):
    import lkgc
    result = lkgc.validate(path)            # ValidationResult
    outcome = lkgc.handle_change(path)      # what the watcher calls
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import sys
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[2] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.environ.get("AMOS_WORKSPACE") or _paths.home())
REJECTIONS_FILE = Path(
    os.environ.get("LKGC_REJECTIONS_FILE", _paths.data() / "config-rejections.jsonl")
)

KNOWN_GOOD_RE = re.compile(r"\.known-good(\.[A-Za-z0-9]+)?$")
CANDIDATE_SUFFIX = ".candidate"

# Per-file required top-level keys for JSON known-goods. A file not listed
# here still has to parse and be a JSON object; list it to assert more.
# Values are (key, expected_type) pairs.
JSON_REQUIRED: dict[str, list[tuple[str, type]]] = {
    "claude-settings.known-good.json": [("hooks", dict)],
}


@dataclass
class ValidationResult:
    path: Path
    validator: str          # "json" | "crontab" | "logrotate" | "none"
    error: Optional[str]    # None on pass

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class Outcome:
    """What handle_change() did. action is one of:
    promoted      candidate passed, os.replace()d over the known-good file
    rejected      candidate failed; known-good untouched, rejection logged
    direct-edit-ok        a known-good file was edited in place and passes
    direct-edit-rejected  ... and fails; logged, nothing reverted
    """
    action: str
    path: Path
    target: Path
    validator: str
    error: Optional[str] = None

    def summary(self) -> str:
        if self.action == "promoted":
            return f"LKGC promoted {self.path.name} -> {self.target.name}"
        if self.action == "direct-edit-ok":
            return f"LKGC ok {self.target.name} ({self.validator})"
        return f"LKGC {self.action} {self.path.name} [{self.validator}]: {self.error}"


# --- classification ----------------------------------------------------------

def classify(path) -> Optional[tuple[str, Path]]:
    """Return ("candidate", target) or ("known-good", path), or None."""
    p = Path(path)
    name = p.name
    if name.endswith(CANDIDATE_SUFFIX):
        base = name[: -len(CANDIDATE_SUFFIX)]
        if KNOWN_GOOD_RE.search(base):
            return "candidate", p.with_name(base)
        return None
    if KNOWN_GOOD_RE.search(name):
        return "known-good", p
    return None


def kind_for(target) -> Optional[str]:
    """Pick the validator from the known-good file's name."""
    name = Path(target).name.lower()
    if "crontab" in name:
        return "crontab"
    if "logrotate" in name:
        return "logrotate"
    if name.endswith(".json"):
        return "json"
    return None


# --- json --------------------------------------------------------------------

def validate_json(path, *, required_for: Optional[str] = None) -> Optional[str]:
    """json.load + required-key assertions keyed on the known-good name."""
    p = Path(path)
    try:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as e:
        return f"cannot read: {e}"
    except json.JSONDecodeError as e:
        return f"invalid JSON at line {e.lineno} col {e.colno}: {e.msg}"
    if not isinstance(data, dict):
        return f"top level must be an object, got {type(data).__name__}"

    key = required_for or p.name
    for name, typ in JSON_REQUIRED.get(key, []):
        if name not in data:
            return f"missing required key {name!r}"
        if not isinstance(data[name], typ):
            return f"key {name!r} must be {typ.__name__}, got {type(data[name]).__name__}"

    if key == "claude-settings.known-good.json":
        return _check_claude_settings(data)
    return None


def _check_claude_settings(data: dict) -> Optional[str]:
    """The settings known-good exists to carry the PreToolUse safety rails;
    a version that drops them parses fine and is still wrong."""
    hooks = data["hooks"]
    pre = hooks.get("PreToolUse")
    if not isinstance(pre, list) or not pre:
        return "hooks.PreToolUse must be a non-empty list"
    for i, entry in enumerate(pre):
        if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
            return f"hooks.PreToolUse[{i}] must be an object with a 'hooks' list"
        for j, hook in enumerate(entry["hooks"]):
            if not isinstance(hook, dict) or hook.get("type") != "command" \
                    or not isinstance(hook.get("command"), str) or not hook["command"].strip():
                return (f"hooks.PreToolUse[{i}].hooks[{j}] must be "
                        "{type: 'command', command: <non-empty string>}")
    return None


# --- crontab -----------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DAYS = {d: i for i, d in enumerate(
    ["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}

# (low, high, names) per field — minute hour dom month dow. dow 7 == sun.
_FIELDS = [
    ("minute", 0, 59, None),
    ("hour", 0, 23, None),
    ("day-of-month", 1, 31, None),
    ("month", 1, 12, _MONTHS),
    ("day-of-week", 0, 7, _DAYS),
]
_SPECIALS = {"@reboot", "@yearly", "@annually", "@monthly",
             "@weekly", "@daily", "@midnight", "@hourly"}
_ENV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=")
_ITEM_RE = re.compile(r"^(\*|([A-Za-z0-9]+)(?:-([A-Za-z0-9]+))?)(?:/(\d+))?$")


def _cron_value(tok: str, low: int, high: int, names) -> Optional[int]:
    if tok.isdigit():
        v = int(tok)
    elif names is not None and tok.lower() in names:
        v = names[tok.lower()]
    else:
        return None
    return v if low <= v <= high else None


def _cron_field_error(field: str, label: str, low: int, high: int, names) -> Optional[str]:
    for item in field.split(","):
        m = _ITEM_RE.match(item)
        if not m:
            return f"bad {label} item {item!r}"
        whole, a, b, step = m.groups()
        if whole != "*":
            va = _cron_value(a, low, high, names)
            if va is None:
                return f"{label} value {a!r} out of range {low}-{high}"
            if b is not None:
                vb = _cron_value(b, low, high, names)
                if vb is None:
                    return f"{label} value {b!r} out of range {low}-{high}"
                if vb < va:
                    return f"{label} range {item!r} is reversed"
        if step is not None and int(step) < 1:
            return f"{label} step in {item!r} must be >= 1"
    return None


def cron_line_error(line: str) -> Optional[str]:
    """Dry-parse one crontab line; None if cron would accept it."""
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    if s.startswith("@"):
        parts = s.split(None, 1)
        if parts[0] not in _SPECIALS:
            return f"unknown special schedule {parts[0]!r}"
        if len(parts) < 2 or not parts[1].strip():
            return f"{parts[0]} has no command"
        return None
    if _ENV_RE.match(s):
        return None
    parts = s.split(None, 5)
    if len(parts) < 6:
        return f"expected 5 schedule fields and a command, got {len(parts)} token(s)"
    for tok, (label, low, high, names) in zip(parts[:5], _FIELDS):
        err = _cron_field_error(tok, label, low, high, names)
        if err:
            return err
    if not parts[5].strip():
        return "schedule has no command"
    return None


def validate_crontab(path) -> Optional[str]:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        return f"cannot read: {e}"
    except UnicodeDecodeError as e:
        return f"not UTF-8 text: {e}"
    if not text.strip():
        return "empty crontab (refusing: would silently uninstall every job)"
    if not text.endswith("\n"):
        return "missing newline before EOF (cron rejects this)"
    for lineno, line in enumerate(text.splitlines(), start=1):
        err = cron_line_error(line)
        if err:
            return f"line {lineno}: {err}"
    return None


# --- logrotate ---------------------------------------------------------------

_LR_NOISE_RE = re.compile(r"debug mode does nothing", re.IGNORECASE)
_LR_PROBLEM_RE = re.compile(r"^(error|warning):", re.IGNORECASE)


def _brace_balance_error(text: str) -> Optional[str]:
    depth = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        code = line.split("#", 1)[0]
        for ch in code:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return f"line {lineno}: unexpected '}}'"
    if depth != 0:
        return f"unbalanced braces ({depth} unclosed)"
    return None


def validate_logrotate(path) -> Optional[str]:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        return f"cannot read: {e}"
    except UnicodeDecodeError as e:
        return f"not UTF-8 text: {e}"
    if not text.strip():
        return "empty logrotate config"
    err = _brace_balance_error(text)
    if err:
        return err

    exe = shutil.which("logrotate")
    if not exe:
        return "logrotate binary not found (fail closed)"
    with tempfile.TemporaryDirectory(prefix="lkgc-lr-") as tmp:
        state = Path(tmp) / "state"
        try:
            proc = subprocess.run(
                [exe, "-d", "-s", str(state), str(p)],
                capture_output=True, text=True, timeout=30,
            )
        except subprocess.TimeoutExpired:
            return "logrotate -d timed out after 30s"
    problems = [
        ln.strip() for ln in (proc.stdout + proc.stderr).splitlines()
        if _LR_PROBLEM_RE.match(ln.strip()) and not _LR_NOISE_RE.search(ln)
    ]
    if proc.returncode != 0 and not problems:
        problems.append(f"logrotate -d exited {proc.returncode}")
    if problems:
        return "; ".join(problems[:3])
    return None


# --- dispatch ----------------------------------------------------------------

VALIDATORS: dict[str, Callable[[Path], Optional[str]]] = {
    "json": validate_json,
    "crontab": validate_crontab,
    "logrotate": validate_logrotate,
}


def validate(path, kind: Optional[str] = None, *, target=None) -> ValidationResult:
    """Validate `path` as the config type of `target` (default: itself).

    For a candidate, pass target=<known-good path> so the JSON required-key
    lookup and type detection key on the known-good name, not the
    `.candidate` one.
    """
    p = Path(path)
    t = Path(target) if target is not None else p
    kind = kind or kind_for(t)
    if kind is None:
        return ValidationResult(p, "none", f"no validator for {t.name!r}")
    if kind not in VALIDATORS:
        return ValidationResult(p, kind, f"unknown validator {kind!r}")
    if kind == "json":
        err = validate_json(p, required_for=t.name)
    else:
        err = VALIDATORS[kind](p)
    return ValidationResult(p, kind, err)


# --- rejections + promotion --------------------------------------------------

def record_rejection(path, validator: str, error: str, *, target=None,
                     action: str = "rejected") -> dict:
    """Append one structured line to data/config-rejections.jsonl."""
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "path": str(path),
        "target": str(target) if target is not None else str(path),
        "validator": validator,
        "error": error,
        "action": action,
    }
    try:
        REJECTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(REJECTIONS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass  # the gate still holds; only the audit line is lost
    return rec


def promote(candidate, target) -> Outcome:
    """Validate `candidate` as `target`'s type; on pass os.replace() it over
    `target` (atomic, same directory). On fail leave both files alone and
    log the rejection.

    A symlink candidate is rejected outright, before validation. validate()
    opens THROUGH the path (so a symlink to a valid file passes), but
    os.replace(c, t) renames the symlink ITSELF onto the known-good name —
    leaving the known-good file a symlink forever after. Every later edit
    then lands on the link target, which never gets validated again and does
    not even fire an inotify event on the watched known-good path: the gate
    goes dark silently. This is the exact inverse of this module's contract
    ("a broken candidate can never become the known-good copy").
    See the review of 2026-09-04, finding 2.
    """
    c, t = Path(candidate), Path(target)
    if c.is_symlink():
        err = "candidate is a symlink; promoting it would replace the known-good file with a symlink, disabling the gate silently"
        record_rejection(c, "none", err, target=t)
        return Outcome("rejected", c, t, "none", err)
    if not c.is_file():
        err = "candidate is not a regular file"
        record_rejection(c, "none", err, target=t)
        return Outcome("rejected", c, t, "none", err)
    # Same bypass, hardlink form: is_file() is true for a second name of an
    # inode, and os.replace() would make the known-good file share that inode
    # with a path elsewhere. An in-place write through the other name then
    # changes the known-good contents with no event on the watched path and
    # no validation. Reproduced 2026-09-25 against this branch before the fix.
    if c.lstat().st_nlink > 1:
        err = "candidate is hardlinked elsewhere (st_nlink > 1); promoting it would let writes through the other name bypass the gate"
        record_rejection(c, "none", err, target=t)
        return Outcome("rejected", c, t, "none", err)
    res = validate(c, target=t)
    if not res.ok:
        record_rejection(c, res.validator, res.error, target=t)
        return Outcome("rejected", c, t, res.validator, res.error)
    os.replace(c, t)
    return Outcome("promoted", c, t, res.validator)


def handle_change(path) -> Optional[Outcome]:
    """Watcher entry point. Returns None for paths this gate does not own,
    or for a candidate that no longer exists (already promoted/removed)."""
    cls = classify(path)
    if cls is None:
        return None
    role, target = cls
    p = Path(path)
    # exists() follows symlinks; a dangling symlink candidate must still be
    # handed to promote() so it is rejected on the record, not dropped.
    if not (p.exists() or p.is_symlink()):
        return None
    if role == "candidate":
        return promote(p, target)
    # Direct edit of a known-good file: cannot revert (the old content is
    # gone), but a failing one must not pass silently.
    res = validate(p)
    if res.ok:
        return Outcome("direct-edit-ok", p, p, res.validator)
    record_rejection(p, res.validator, res.error, action="direct-edit-rejected")
    return Outcome("direct-edit-rejected", p, p, res.validator, res.error)
