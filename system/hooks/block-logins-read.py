#!/usr/bin/env python3
"""PreToolUse hook: no agent session reads the website login store, its key or its release token.

The dashboard keeps website logins in `<workspace>/data/logins.db` (passwords and notes are
ciphertext), sealed with `<workspace>/config/secrets/logins-key`; a filling client reaches the
release route with `<workspace>/config/secrets/logins-release-token` (docs/SECRETS.md, "Website
logins"). The dashboard reads those files. A session never does, so a session can never be talked
into printing a login.

Wired in config/claude-settings.json for `Bash|Read|Edit|Write|MultiEdit|NotebookEdit|Grep|Glob`.
The workspace is KARAKOS_HOME, else WORKSPACE_ROOT, else the checkout this file sits in. Stdlib
only. Deny by JSON on stdout (exit 0); malformed input fails open.

Protected: P_FILES (the database and its -wal/-shm/-journal, the key, the release token), P_NAMES
(a file name in `data/` or the secrets folder may also START with a protected name:
`logins.db-wal`) and the secrets folder itself (`config/secrets`, or SECRETS_DIR). `data/` holds
ordinary files too, so only the login files in it are refused. Every path is resolved with
`os.path.realpath` (a symlink to a protected file is the file; a file that does not exist yet
resolves too).

Path tools (Read, Edit, Write, MultiEdit: `file_path`; NotebookEdit: `notebook_path`; Grep, Glob:
`path`): deny a path that resolves to a protected file, or to a file beside them whose name starts
with a protected name. Grep and Glob are also denied on the secrets folder, and Grep on `config/`
and `data/`.

Bash, any one of these denies (SAFE_VERBS never read content: ls stat test [ [[ getfacl namei):
  R1  a token (or the right side of `--flag=value` / `VAR=value`), after `~` / `$HOME` /
      `$WORKSPACE_ROOT` expansion and globbing against the payload cwd, resolves to a protected file
      (denied unless the segment's verb is safe) or to the secrets folder (denied unless the verb is
      safe or cd, pushd, echo, printf, pwd). Redirect operands are never safe.
  R2  the command text, quoted strings and heredoc bodies included, names a protected directory
      (`data/` or `config/secrets`) AND a protected name (catches `python3 -c "open('.../logins-key')"`
      and `cd config/secrets && cat logins-key`); allowed only when every segment's verb is safe.
  R3  the command text holds the absolute realpath of a protected file; allowed only when every verb is safe.
  R4  `bash -c` / `sh -c` payloads, `$(...)`, backticks and heredoc bodies fed to a shell are checked
      again with the same rules (depth cap 5).
Deliberately not blocked: a name with no protected directory and no resolving path
(`rg logins.db lib/`), `ls`/`stat`/`test` on the files, a temp fixture named logins.db,
`LOGINS_DB_PATH=/tmp/x/logins.db npm test`.
Side effect to know: a heredoc or quoted text that spells out both a protected directory and a
protected name is denied; write such prose with the Write tool, not into the command.

Limits: this is a guard against a session reading a login by mistake or on request, not a
sandbox. A command that builds the file name at run time (`"log""ins-key"`, `base64 -d`,
`find ... -name 'logins*' -exec cat {} +`) is not caught, and neither is a recursive search of the
whole workspace through a verb other than rg/grep/egrep/fgrep/ag/ack.

The deny is logged to logs/blocked-logins-read.jsonl as {ts, rule, tool, agent_id, agent_type}:
never the command text and never a path. The refusal itself names the argument that matched, so a
search that was refused for its folder can be narrowed.

Tests: tests/test_block_logins_read.py.
"""
from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]
LOG_NAME = "blocked-logins-read.jsonl"
LOG = None  # tests set a path; otherwise <workspace>/logs/LOG_NAME

REASON = (
    "Reading the website login store, its key or its release token is refused for every agent. "
    "Use the Logins screen in the dashboard, or ask the person who owns the login. "
    "The dashboard reads these files; a session never does."
)

TEXT_CAP = 200  # characters of the caller's own argument quoted back in a refusal

P_NAMES = ("logins.db", "logins-key", "logins-release-token")
SAFE_VERBS = {"ls", "stat", "test", "[", "[[", "getfacl", "namei"}
DIR_VERBS = SAFE_VERBS | {"cd", "pushd", "echo", "printf", "pwd"}
SEARCH_VERBS = {"rg", "grep", "egrep", "fgrep", "ag", "ack"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
MAX_DEPTH = 5
PATH_FIELDS = {
    "Read": "file_path",
    "Edit": "file_path",
    "Write": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
    "Grep": "path",
    "Glob": "path",
}
# A protected directory as written: `data/`, `cd data`, `config/secrets`, `secrets/`.
_DIR_TEXT = re.compile(
    r"\bcd\s+(?:[^\s;&|]*/)?data(?![\w.-])|(?<![\w.-])data/"
    r"|(?<![\w.-])config/secrets(?![\w.-])|(?<![\w.-])secrets/"
)
_REDIRECT_OP = re.compile(r"^\d*[<>]+&?$")
_WILD = re.compile(r"[*?\[]")


def home() -> str:
    return os.path.expanduser("~")


def workspace() -> str:
    """Same order as lib/paths.py."""
    return os.environ.get("KARAKOS_HOME") or os.environ.get("WORKSPACE_ROOT") or str(CHECKOUT)


class Guarded:
    """The protected paths as realpaths, for the current environment."""

    def __init__(self) -> None:
        ws = workspace()
        data = os.path.join(ws, "data")
        secrets = [os.path.join(ws, "config", "secrets")]
        if os.environ.get("SECRETS_DIR"):
            secrets.append(os.environ["SECRETS_DIR"])
        files = [os.path.join(data, "logins.db" + s) for s in ("", "-wal", "-shm", "-journal")]
        files += [os.path.join(d, n) for d in secrets for n in ("logins-key", "logins-release-token")]
        # The dashboard's own overrides, when the session can see them.
        for name in ("LOGINS_DB_PATH", "LOGINS_KEY_PATH", "LOGINS_RELEASE_TOKEN_PATH"):
            if os.environ.get(name):
                files.append(os.environ[name])
        self.files = {os.path.realpath(f) for f in files}
        # Whole folders that are secret.
        self.dirs = {os.path.realpath(d) for d in secrets}
        # Folders where a name starting with a protected name is protected too.
        self.homes = self.dirs | {os.path.realpath(data)}
        # A recursive search from here reaches them.
        self.parents = {os.path.realpath(os.path.join(ws, "config")), os.path.realpath(data)}


def expand_home(text: str) -> str:
    """Expand $HOME, the workspace variables and a word-leading ~ the way the shell would."""
    h = home()
    ws = workspace()
    text = re.sub(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])", lambda _m: h, text)
    text = re.sub(
        r"\$\{(?:WORKSPACE_ROOT|KARAKOS_HOME)\}|\$(?:WORKSPACE_ROOT|KARAKOS_HOME)(?![A-Za-z0-9_])",
        lambda _m: ws, text)
    return re.sub(r"(?<![\w~])~(?=/|\s|$|[\"'])", lambda _m: h, text)


def resolve(raw: str, cwd: str) -> str:
    p = expand_home(raw)
    if not os.path.isabs(p):
        p = os.path.join(cwd or os.getcwd(), p)
    return os.path.realpath(p)


def is_protected_file(rp: str, g: Guarded) -> bool:
    if rp in g.files:
        return True
    return os.path.dirname(rp) in g.homes and os.path.basename(rp).startswith(P_NAMES)


def path_denied(raw: str, cwd: str, tool: str) -> bool:
    g = Guarded()
    rp = resolve(raw, cwd)
    if is_protected_file(rp, g):
        return True
    if tool in ("Grep", "Glob") and rp in g.dirs:
        return True
    return tool == "Grep" and rp in g.parents


# --- command splitting (kept in this file: hooks do not import each other) ---

def split_top_level(cmd):
    """Split a Bash command into top-level segments.

    Splits on `;`, `&&`, `||`, `|`, `&`, and newlines, respecting
    quotes, backslash escapes, `$(...)`/backtick substitution, and heredocs.
    Heredoc BODIES are excluded from segments (they are data to the shell) but
    collected as (owning_line_text, body) pairs so a body piped into a shell
    interpreter can be recursively checked as a command.

    Returns (segments, heredocs).
    """
    segs, buf = [], []
    heredocs = []          # (text of the line that opened it, body text)
    i, n = 0, len(cmd)
    quote = None
    depth = 0
    pending_heredocs = []

    def flush():
        s = "".join(buf).strip()
        if s:
            segs.append(s)
        buf.clear()

    while i < n:
        ch = cmd[i]

        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(cmd[i + 1]); i += 2; continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch == "\\" and i + 1 < n:
            buf.append(ch); buf.append(cmd[i + 1]); i += 2; continue

        if ch in "'\"":
            quote = ch; buf.append(ch); i += 1; continue

        # Heredoc introducer: <<, <<-, with an optionally quoted tag.
        if cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            j = i + 2
            if j < n and cmd[j] == "-":
                j += 1
            while j < n and cmd[j] == " ":
                j += 1
            q = cmd[j] if j < n and cmd[j] in "'\"" else None
            k = j + 1 if q else j
            tag = []
            while k < n and (cmd[k] not in " \t\n;&|)" if not q else cmd[k] != q):
                tag.append(cmd[k]); k += 1
            if q and k < n:
                k += 1
            if tag:
                pending_heredocs.append("".join(tag))
            buf.append(cmd[i:k]); i = k; continue

        if ch == "`":
            depth = 0 if depth else 1
            buf.append(ch); i += 1; continue
        if cmd.startswith("$(", i):
            depth += 1; buf.append("$("); i += 2; continue
        if ch == ")" and depth:
            depth -= 1; buf.append(ch); i += 1; continue

        if depth:
            buf.append(ch); i += 1; continue

        if ch == "\n":
            line_text = "".join(buf).strip()
            while pending_heredocs:
                tag = pending_heredocs.pop(0)
                end = cmd.find(f"\n{tag}\n", i)
                if end == -1:
                    end = cmd.find(f"\n{tag}", i)
                body_end = n if end == -1 else end
                heredocs.append((line_text, cmd[i + 1:body_end]))
                i = n if end == -1 else min(n, end + len(tag) + 1)
            flush()
            i += 1
            continue

        if cmd.startswith("&&", i) or cmd.startswith("||", i):
            flush(); i += 2; continue
        if ch == "&":
            if (buf and buf[-1] == ">") or cmd[i + 1:i + 2] == ">":
                buf.append(ch); i += 1; continue
            flush(); i += 1; continue
        if ch in ";|":
            flush(); i += 1; continue

        buf.append(ch); i += 1

    # Unterminated heredoc at EOF (no trailing newline).
    if pending_heredocs:
        heredocs.append(("".join(buf).strip(), ""))
    flush()
    return segs, heredocs


def extract_substitutions(s):
    """Return the contents of $(...) and `...` — they EXECUTE, so check them."""
    found = []
    i, n = 0, len(s)
    while i < n:
        if s.startswith("$(", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if s.startswith("$(", j):
                    depth += 1; j += 2; continue
                if s[j] == ")":
                    depth -= 1
                j += 1
            found.append(s[i + 2:j - 1])
            i = j
            continue
        if s[i] == "`":
            j = s.find("`", i + 1)
            if j == -1:
                break
            found.append(s[i + 1:j])
            i = j + 1
            continue
        i += 1
    return found


_FLAG_WITH_ARG = {
    "sudo": {"-u", "-g", "-p", "-h", "-C"},
    "timeout": {"-k", "-s"},
    "nice": {"-n"},
    "ionice": {"-c", "-n", "-p"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-a", "-s"},
    "stdbuf": set(),
    "env": set(),
    "flock": {"-w"},
    "systemd-run": {"--unit", "--on-active", "--setenv", "-p"},
}
_PLAIN_WRAPPERS = {"command", "builtin", "nohup", "time", "setsid"}


def strip_wrappers(seg):
    """Drop VAR=val prefixes and wrapper commands so the real program leads."""
    toks = seg.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            i += 1
            continue
        if t in _PLAIN_WRAPPERS:
            i += 1
            continue
        if t in _FLAG_WITH_ARG:
            argful = _FLAG_WITH_ARG[t]
            i += 1
            while i < len(toks) and toks[i].startswith("-"):
                flag = toks[i].split("=")[0]
                if flag in argful and "=" not in toks[i] and i + 1 < len(toks):
                    i += 2
                else:
                    i += 1
            if t == "timeout" and i < len(toks):
                i += 1  # the DURATION argument
            if t == "env":
                while i < len(toks) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i]):
                    i += 1
            continue
        break
    return " ".join(toks[i:])


def shell_dash_c_payload(seg):
    """If seg runs `bash -c '...'` (any shell), return the payload string."""
    stripped = strip_wrappers(seg)
    toks = stripped.split(None, 1)
    if not toks or toks[0].rsplit("/", 1)[-1] not in SHELLS:
        return None
    rest = toks[1] if len(toks) > 1 else ""
    m = re.search(r"(?:^|\s)-c\s+(.*)", rest, re.S)
    if not m:
        return None
    payload = m.group(1).strip()
    if payload[:1] in "'\"" and payload[-1:] == payload[:1] and len(payload) >= 2:
        payload = payload[1:-1]
    return payload


# --- the checks ---


def clip(text: str) -> str:
    """The caller's own argument on one line, short enough to quote."""
    text = " ".join(text.split())
    return text if len(text) <= TEXT_CAP else text[:TEXT_CAP] + "..."


def first_word(seg: str) -> str:
    toks = strip_wrappers(seg).split()
    return toks[0].rsplit("/", 1)[-1] if toks else ""


def tokens_of(seg: str):
    try:
        return shlex.split(seg)
    except ValueError:
        return [t.strip("'\"") for t in seg.split()]


def glob_hits(pat_raw: str, cwd: str, g: Guarded):
    """(file_hit, dir_hit) for a token with wildcards: real matches, and the protected paths the pattern would
    match even though they do not exist yet."""
    pat = expand_home(pat_raw)
    if not os.path.isabs(pat):
        pat = os.path.join(cwd or os.getcwd(), pat)
    d, b = os.path.split(pat)
    if not _WILD.search(d):
        pat = os.path.join(os.path.realpath(d), b)
    real = set()
    try:
        real = {os.path.realpath(m) for m in glob.glob(pat)}
    except Exception:
        pass
    file_hit = any(is_protected_file(m, g) for m in real) or any(
        fnmatch.fnmatchcase(f, pat) for f in g.files
    )
    dir_hit = any(m in g.dirs for m in real) or any(fnmatch.fnmatchcase(x, pat) for x in g.dirs)
    return file_hit, dir_hit


def check_command(cmd: str, cwd: str, depth: int = 0):
    """Return (rule name, what matched) when cmd (or anything it executes) is denied, else None."""
    if depth > MAX_DEPTH or not cmd.strip():
        return None
    g = Guarded()
    segments, heredocs = split_top_level(cmd)
    firsts = [first_word(s) for s in segments]
    all_safe = bool(firsts) and all(f in SAFE_VERBS for f in firsts)
    text = expand_home(cmd)

    # R2: a protected directory and a protected name in the same text (quotes and heredoc bodies included).
    named = next((n for n in P_NAMES if n in text), None)
    where = _DIR_TEXT.search(text)
    if where and named and not all_safe:
        return "R2", f"the command text holds both `{where.group(0).strip()}` and `{named}`"
    # R3: the absolute realpath of a protected file in the text.
    full = None if all_safe else next((f for f in sorted(g.files) if f in text), None)
    if full:
        return "R3", f"the command text holds `{full}`"

    for seg, verb in zip(segments, firsts):
        # R1: tokens that resolve to a protected file or directory.
        after_redirect = False
        for tok in tokens_of(seg):
            is_op = bool(_REDIRECT_OP.match(tok))
            redirected = after_redirect or tok.startswith(("<", ">")) or bool(re.match(r"^\d+[<>]", tok))
            after_redirect = is_op
            if is_op:
                continue
            cands = [tok]
            if "=" in tok:
                cands.append(tok.split("=", 1)[1])
            for c in cands:
                c = re.sub(r"^\d*[<>]+&?", "", c)
                if not c or c in ("[", "[[", "]", "]]"):
                    continue
                if _WILD.search(c):
                    file_hit, dir_hit = glob_hits(c, cwd, g)
                else:
                    rp = resolve(c, cwd)
                    file_hit = is_protected_file(rp, g)
                    dir_hit = rp in g.dirs
                    if rp in g.parents and verb in SEARCH_VERBS:
                        return "R1", (f"the argument `{clip(c)}` is a folder that holds these files; "
                                      "search a folder or file inside it instead")
                if file_hit and (redirected or verb not in SAFE_VERBS):
                    return "R1", f"the argument `{clip(c)}` is one of these files"
                if dir_hit and (redirected or verb not in DIR_VERBS):
                    return "R1", f"the argument `{clip(c)}` is the folder that holds the keys"
        # R4: whatever the segment executes.
        for sub in extract_substitutions(seg):
            hit = check_command(sub, cwd, depth + 1)
            if hit:
                return hit
        payload = shell_dash_c_payload(seg)
        if payload:
            hit = check_command(payload, cwd, depth + 1)
            if hit:
                return hit
    for line_text, body in heredocs:
        prog = strip_wrappers(line_text).split(None, 1)
        if prog and prog[0].rsplit("/", 1)[-1] in SHELLS:
            hit = check_command(body, cwd, depth + 1)
            if hit:
                return hit
    return None


def decide(hook_input: dict):
    """(rule, what matched) for a denied call, else None."""
    tool = hook_input.get("tool_name")
    tin = hook_input.get("tool_input") or {}
    cwd = str(hook_input.get("cwd") or "")
    if tool == "Bash":
        cmd = str(tin.get("command", ""))
        return check_command(cmd, cwd) if cmd else None
    field = PATH_FIELDS.get(tool)
    if field:
        raw = tin.get(field)
        if isinstance(raw, str) and raw and path_denied(raw, cwd, tool):
            return "path", f"`{field}` is `{clip(raw)}`"
    return None


def main() -> int:
    try:
        hook_input = json.load(sys.stdin) if not sys.stdin.isatty() else {}
    except json.JSONDecodeError:
        return 0
    if not isinstance(hook_input, dict):
        return 0
    try:
        hit = decide(hook_input)
    except Exception:
        return 0  # fail open on anything unexpected; this guard must never wedge a session
    if hit:
        rule, what = hit
        try:
            log = LOG or Path(workspace()) / "logs" / LOG_NAME
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a") as f:
                f.write(json.dumps({
                    "ts": time.time(),
                    "rule": rule,
                    "tool": hook_input.get("tool_name"),
                    "agent_id": hook_input.get("agent_id"),
                    "agent_type": hook_input.get("agent_type"),
                }) + "\n")
        except Exception:
            pass
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"{REASON} What matched: {what}.",
            }
        }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
