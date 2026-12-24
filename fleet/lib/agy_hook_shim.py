"""agy_hook_shim — run our Claude PreToolUse guards and permissions.deny rules under agy.

agy (1.5.20+) has lifecycle hooks (`~/.gemini/config/hooks.json`). This shim is the one
command every karakos-guards entry calls. For PreToolUse it reads the same Claude
settings files a Claude leg reads, maps the agy tool call to its Claude shape
(`agy_transcript_export.claude_tool`), enforces `permissions.deny`, runs the matching
hook scripts with a Claude-shaped payload and answers agy in its own JSON.

Nothing is duplicated into a second guard list. Fails open (decision `ask`); never
prints `{}` for PreToolUse (agy treats `{}` as a deny). Every call is appended to
logs/agy-hook-audit.jsonl. Design: spec agy-pretool-guards (2026-11-29).
Docs: docs/agy-fallback.md, section "Guards under agy".
"""
from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import shlex
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import paths
from agy_transcript_export import (USER_OPEN, agent_for_cwd, claude_tool, export_conversation,
                                   read_transcript, split_prompt, transcript_path, unclaude_input)

# Hooks that read the Claude transcript: the shim exports the agy conversation first.
NEEDS_TRANSCRIPT = {"block_build_on_lookinto.py"}

# Hook scripts that cannot or must not run under agy (matched on the script basename).
SKIP_SCRIPTS = {
    "raise_bash_timeout.py",       # agy has no 120 s Bash ceiling
    "block_model_routing.py",      # matches Agent/Task, which agy does not have
    "block_repeat_loop_stop.py",   # matches ScheduleWakeup, which agy does not have
    "pre_tool_use.py",             # gear lines: the karakos-host relay posts them from agy steps
    "pretool_silent_turn.py",      # silent hive turns never go to agy
    "resolve_symlink_edit.py",     # heals a Claude Edit/Write symlink block; agy unverified
    "amos-drift-hook.py",          # PTY-supervisor housekeeping; the host owns it
}
# Stop hooks the shim never runs under agy.
SKIP_STOP_SCRIPTS = {"amos-drift-hook.py"}  # host-owned housekeeping
# Stop bounces allowed per turn (agy's executionNum starts at 0; its own continuationActive is not trusted).
STOP_CAP = 3
# Substrings of a command that mark a Playwright MCP rail (agy has its own browser_* tools).
SKIP_COMMAND_MARKERS = ("clear-browser-lock", "ui-preview")

DEFAULT_TIMEOUT = 30.0
ASK = {"decision": "ask"}
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_LEADING_ASSIGN_RE = re.compile(r"""^\s*[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|\S*)\s+""")
_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||;|\||\n")
_BASH_RULE_RE = re.compile(r"^Bash\((.*):\*\)$")
_MCP_RULE_RE = re.compile(r"^mcp__[^()\s]+$")


# ---------------------------------------------------------------- paths

def real_home() -> str:
    return pwd.getpwuid(os.getuid()).pw_dir


def workspace() -> Path:
    return paths.home()


def audit_path() -> Path:
    env = os.environ.get("AGY_HOOK_AUDIT_LOG")
    return Path(env) if env else paths.logs() / "agy-hook-audit.jsonl"


def _load_json(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _agent_dir_name(cwd: str, ws: Path) -> str:
    if not cwd:
        return ""
    try:
        rel = Path(os.path.realpath(cwd)).relative_to(
            Path(os.path.realpath(ws)) / "projects" / "pty-supervisor" / "agents")
    except ValueError:
        return ""
    return rel.parts[0] if rel.parts else ""


# ---------------------------------------------------------------- settings

def settings_for(cwd: str, *, home: str | os.PathLike | None = None,
                 workspace_dir: str | os.PathLike | None = None) -> tuple[str, list[tuple[Path, dict]]]:
    """(agent name or "", [(settings path, parsed json), ...]) per Claude's resolution order."""
    ws = Path(workspace_dir) if workspace_dir else workspace()
    user_path = os.environ.get("AGY_HOOK_USER_SETTINGS")
    candidates = [Path(user_path) if user_path else Path(home or real_home()) / ".claude" / "settings.json"]
    name = _agent_dir_name(cwd, ws)
    if name:
        candidates.append(ws / "projects" / "pty-supervisor" / "agents" / name / ".claude" / "settings.json")
        candidates.append(ws / ".claude" / "settings.local.json")
    found = []
    for p in candidates:
        data = _load_json(p)
        if data is not None:
            found.append((p, data))
    return name, found


def hooks_for(settings: dict, event: str, source: str = "") -> list[dict]:
    """Flatten settings["hooks"][event] into {matcher, command, timeout, source}, deduplicated."""
    out: list[dict] = []
    seen: set = set()
    groups = (settings.get("hooks") or {}).get(event) if isinstance(settings, dict) else None
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        matcher = group.get("matcher") or ""
        for h in group.get("hooks") or []:
            if not isinstance(h, dict) or h.get("type", "command") != "command" or not h.get("command"):
                continue
            timeout = h.get("timeout")
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
                timeout = DEFAULT_TIMEOUT
            key = (matcher, h["command"], timeout)
            if key in seen:
                continue
            seen.add(key)
            out.append({"matcher": matcher, "command": h["command"], "timeout": timeout, "source": source})
    return out


def matches(matcher: str, tool_name: str) -> bool:
    if matcher in ("", "*"):
        return True
    try:
        return re.fullmatch(matcher, tool_name) is not None
    except re.error:
        return False


# ---------------------------------------------------------------- hook commands

def _expand_home(token: str, home: str) -> str:
    token = token.replace("${HOME}", home).replace("$HOME", home)
    if token == "~" or token.startswith("~/"):
        token = home + token[1:]
    return os.path.expandvars(token)


def _split(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _drop_gate(tokens: list[str]) -> list[str]:
    for i, tok in enumerate(tokens):
        if os.path.basename(tok) == "hosted_gate.py":
            return tokens[i + 1:]
    return tokens


def script_basename(command: str) -> str:
    """Basename of the script a hook command runs (after the gate wrapper and VAR=value words)."""
    for tok in _drop_gate(_split(command)):
        if ENV_ASSIGN_RE.match(tok):
            continue
        return os.path.basename(tok)
    return ""


def strip_gate(command: str, home: str | None = None) -> list[str]:
    home = home or real_home()
    tokens = [_expand_home(t, home) for t in _drop_gate(_split(command))]
    if tokens and ENV_ASSIGN_RE.match(tokens[0]):
        tokens = ["env"] + tokens
    return tokens


def is_skipped(command: str) -> bool:
    stripped = command.lstrip()
    if stripped.startswith("jq ") or any(m in command for m in SKIP_COMMAND_MARKERS):
        return True
    return script_basename(command) in SKIP_SCRIPTS


def run_hook(argv: list[str], payload: dict, timeout: float,
             env: dict | None = None) -> tuple[int, str, str]:
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env, start_new_session=True,
            cwd=cwd if cwd and os.path.isdir(cwd) else None)
    except (OSError, ValueError) as e:
        return 127, "", str(e)
    try:
        out, err = proc.communicate(json.dumps(payload), timeout=timeout)
        return proc.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001 - best effort reap
            pass
        return 124, "", "timeout"
    except OSError as e:
        return 127, "", str(e)


# ---------------------------------------------------------------- permissions.deny

def deny_rules(settings: dict, source: str = "") -> list[tuple[str, str]]:
    perms = settings.get("permissions") if isinstance(settings, dict) else None
    rules = perms.get("deny") if isinstance(perms, dict) else None
    return [(r, source) for r in rules or [] if isinstance(r, str)]


def _strip_assignments(segment: str) -> str:
    segment = segment.strip()
    while True:
        m = _LEADING_ASSIGN_RE.match(segment)
        if not m:
            return segment
        segment = segment[m.end():].strip()


def rule_denies(rule: str, claude_name: str, claude_input: dict) -> bool:
    m = _BASH_RULE_RE.match(rule)
    if m:
        if claude_name != "Bash":
            return False
        prefix = m.group(1).strip()
        command = (claude_input or {}).get("command")
        if not prefix or not isinstance(command, str):
            return False
        for seg in _SEGMENT_SPLIT_RE.split(command):
            seg = _strip_assignments(seg)
            if seg == prefix or seg.startswith(prefix + " "):
                return True
        return False
    if _MCP_RULE_RE.match(rule):
        return claude_name == rule
    return False


# ---------------------------------------------------------------- audit

def audit(row: dict) -> None:
    try:
        p = audit_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _audit_row(event: str, agent: str, payload: dict, **extra) -> dict:
    call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "event": event,
        "agent": agent,
        "conversation": payload.get("conversationId") or "",
        "tool": call.get("name") or "",
        "claude_tool": "",
        "decision": "ask",
        "reason": "",
        "hooks": [],
    }
    row.update(extra)
    return row


# ---------------------------------------------------------------- PreToolUse

def _interpret(rc: int, out: str, err: str) -> tuple[str, dict | None]:
    """(deny reason or "", updatedInput or None) for one hook result."""
    if rc == 2:
        return (err.strip() or "blocked by hook (exit 2)"), None
    if rc != 0:
        return "", None
    text = out.strip()
    if not text:
        return "", None
    try:
        data = json.loads(text)
    except ValueError:
        return "", None
    if not isinstance(data, dict):
        return "", None
    hso = data.get("hookSpecificOutput")
    updated = None
    if isinstance(hso, dict):
        ui = hso.get("updatedInput")
        updated = ui if isinstance(ui, dict) else None
        if hso.get("permissionDecision") in ("deny", "ask"):
            return str(hso.get("permissionDecisionReason") or "denied by hook"), updated
    if data.get("decision") == "block":
        return str(data.get("reason") or "blocked by hook"), updated
    return "", updated


def _overwrite(agy_name: str, claude_input: dict, updated: dict) -> dict | None:
    changed = {k: v for k, v in updated.items() if claude_input.get(k) != v}
    if not changed:
        return None
    if agy_name == "call_mcp_tool":
        return {"Arguments": dict(updated)}
    if agy_name == "search_web":
        return changed
    if agy_name in ("run_command", "read_file", "write_file", "edit_file"):
        return unclaude_input(agy_name, changed)
    return None


def pretool(payload: dict, *, home: str | os.PathLike | None = None,
            workspace_dir: str | os.PathLike | None = None) -> dict:
    home_s = str(home) if home else real_home()
    call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    agy_name = str(call.get("name") or "")
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    cwd = str(payload.get("cwd") or "")
    cname, cinput = claude_tool(agy_name, args)
    agent_label = agent_for_cwd(cwd)
    conv = str(payload.get("conversationId") or "")
    started = time.time()

    _, files = settings_for(cwd, home=home_s, workspace_dir=workspace_dir)
    row = _audit_row("PreToolUse", agent_label, payload, claude_tool=cname)

    def finish(result: dict, decision: str, reason: str = "") -> dict:
        row["decision"], row["reason"] = decision, reason
        audit(row)
        return result

    # permissions.deny, before any hook runs
    for path, data in files:
        for rule, source in deny_rules(data, str(path)):
            if rule_denies(rule, cname, cinput):
                reason = f"Blocked by permissions.deny rule {rule} ({source})"
                return finish({"decision": "deny", "reason": reason}, "deny", reason)

    # hooks: all files, deduplicated, in file order
    entries: list[dict] = []
    seen: set = set()
    for path, data in files:
        for h in hooks_for(data, "PreToolUse", str(path)):
            key = (h["matcher"], h["command"], h["timeout"])
            if key not in seen:
                seen.add(key)
                entries.append(h)
    entries = [h for h in entries if matches(h["matcher"], cname) and not is_skipped(h["command"])]

    hook_payload = {
        "session_id": conv,
        "transcript_path": "",
        "cwd": cwd,
        "hook_event_name": "PreToolUse",
        "tool_name": cname,
        "tool_input": cinput,
        "tool_use_id": call.get("id") or "",
    }
    env = dict(os.environ)
    env["HOME"] = home_s
    transcript = {"path": ""}

    def run_one(h: dict) -> dict:
        t0 = time.time()
        script = script_basename(h["command"])
        pl = hook_payload
        if script in NEEDS_TRANSCRIPT:
            pl = dict(hook_payload, transcript_path=transcript["path"] or "")
        argv = strip_gate(h["command"], home_s)
        if not argv:
            return {"script": script, "rc": 127, "out": "", "err": "empty command", "ms": 0}
        rc, out, err = run_hook(argv, pl, float(h["timeout"]), env)
        return {"script": script, "rc": rc, "out": out, "err": err,
                "ms": int((time.time() - t0) * 1000)}

    # Export the agy conversation once, up front, when a transcript-reading hook is due.
    if any(script_basename(h["command"]) in NEEDS_TRANSCRIPT for h in entries):
        transcript["path"] = export_conversation(conv, agent_label, cwd).get("path") or ""

    results: list[dict] = []
    if entries:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(run_one, entries))

    reasons: list[str] = []
    updated: dict = {}
    for r in results:
        reason, upd = _interpret(r["rc"], r["out"], r["err"])
        if reason:
            reasons.append(reason)
        if upd:
            updated.update(upd)
        if r["rc"] not in (0, 2):
            print(f"agy-hook-shim: {r['script']} rc={r['rc']} {r['err'][:200]!r}", file=sys.stderr)
    row["hooks"] = [{"script": r["script"], "rc": r["rc"], "ms": r["ms"]} for r in results]
    row["ms"] = int((time.time() - started) * 1000)

    if reasons:
        reason = "; ".join(reasons)
        return finish({"decision": "deny", "reason": reason}, "deny", reason)
    out_obj: dict = dict(ASK)
    if updated:
        ow = _overwrite(agy_name, cinput, updated)
        if ow:
            out_obj["overwrite"] = ow
    return finish(out_obj, "ask")


# ---------------------------------------------------------------- Stop

def _last_assistant_message(path: str) -> str:
    """Text of the last PLANNER_RESPONSE that has content, from agy's own transcript."""
    if not path:
        return ""
    for row in reversed(read_transcript(Path(path))):
        if row.get("type") == "PLANNER_RESPONSE":
            text = row.get("content")
            if isinstance(text, str) and text.strip():
                return text
    return ""


def stop(payload: dict, *, home: str | os.PathLike | None = None,
         workspace_dir: str | os.PathLike | None = None) -> dict:
    """Run the agent's Claude Stop hooks. Block = agy `continue` with the hook feedback; allow = {}."""
    if os.environ.get("AGY_HOOKS_STOP") == "off":
        return {}
    home_s = str(home) if home else real_home()
    cwd = str(payload.get("cwd") or "")
    agent, files = settings_for(cwd, home=home_s, workspace_dir=workspace_dir)
    if not agent:
        return {}
    conv = str(payload.get("conversationId") or "")
    try:
        n = int(payload.get("executionNum") or 0)
    except (TypeError, ValueError):
        n = 0
    started = time.time()
    row = _audit_row("Stop", agent, payload, decision="allow", execution_num=n)
    if n >= STOP_CAP:
        row["decision"] = "cap"
        audit(row)
        return {}

    transcript = ""
    try:
        transcript = export_conversation(conv, agent, cwd).get("path") or ""
    except Exception as e:  # noqa: BLE001 - the hooks still run, just without a transcript
        row["error"] = f"export: {type(e).__name__}: {e}"
    last_msg = _last_assistant_message(str(payload.get("transcriptPath") or "") or
                                       (str(transcript_path(conv)) if conv else ""))

    entries: list[dict] = []
    seen: set = set()
    for path, data in files:
        for h in hooks_for(data, "Stop", str(path)):
            key = (h["matcher"], h["command"], h["timeout"])
            if key not in seen:
                seen.add(key)
                entries.append(h)
    entries = [h for h in entries if script_basename(h["command"]) not in SKIP_STOP_SCRIPTS]

    hook_payload = {
        "session_id": conv,
        "transcript_path": transcript,
        "stop_hook_active": n > 0,
        "hook_event_name": "Stop",
        "cwd": cwd,
        "last_assistant_message": last_msg,
    }
    results = _run_event_hooks(entries, hook_payload, home_s)

    lines: list[str] = []
    for r in results:
        reason, _ = _interpret(r["rc"], r["out"], r["err"])
        if reason:
            lines.append(f"[{r['script']}] {reason}")
        if r["rc"] not in (0, 2):
            print(f"agy-hook-shim: {r['script']} rc={r['rc']} {r['err'][:200]!r}", file=sys.stderr)
    row["hooks"] = [{"script": r["script"], "rc": r["rc"], "ms": r["ms"]} for r in results]
    row["ms"] = int((time.time() - started) * 1000)
    if lines:
        reason = "Stop hook feedback:\n" + "\n".join(lines)
        row["decision"], row["reason"] = "continue", reason
        audit(row)
        return {"decision": "continue", "reason": reason}
    audit(row)
    return {}


# ---------------------------------------------------------------- SessionStart and PreInvocation

def _additional_context(stdout: str) -> str:
    """Context a hook injects: hookSpecificOutput.additionalContext from JSON stdout, else plain stdout."""
    text = (stdout or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict):
        return text
    hso = data.get("hookSpecificOutput")
    if isinstance(hso, dict) and isinstance(hso.get("additionalContext"), str):
        return hso["additionalContext"].strip()
    return ""


def _prompt_state_path(conversation_id: str) -> Path:
    env = os.environ.get("AGY_HOOK_STATE_DIR")
    base = Path(env) if env else paths.state() / "agy-hook"
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", conversation_id) or "_"
    return base / f"{safe}.json"


def _inject(context: str) -> dict:
    return {"injectSteps": [{"systemMessage": {"systemMessage": context}}]}


def _skip(event: str, payload: dict, reason: str) -> dict:
    """A call that runs no hook still writes its one audit row (decision none), as PreToolUse does."""
    audit(_audit_row(event, agent_for_cwd(str(payload.get("cwd") or "")), payload,
                     decision="none", reason=reason))
    return {}


def _event_entries(files: list[tuple[Path, dict]], event: str, match_name: str) -> list[dict]:
    """Hook entries for one event across the settings files, deduplicated, matcher-filtered, skip-listed."""
    entries: list[dict] = []
    seen: set = set()
    for path, data in files:
        for h in hooks_for(data, event, str(path)):
            key = (h["matcher"], h["command"], h["timeout"])
            if key in seen:
                continue
            seen.add(key)
            if matches(h["matcher"], match_name) and not is_skipped(h["command"]):
                entries.append(h)
    return entries


def _run_event_hooks(entries: list[dict], payload: dict, home_s: str) -> list[dict]:
    if not entries:
        return []
    env = dict(os.environ)
    env["HOME"] = home_s

    def run_one(h: dict) -> dict:
        t0 = time.time()
        script = script_basename(h["command"])
        argv = strip_gate(h["command"], home_s)
        if not argv:
            return {"script": script, "rc": 127, "out": "", "err": "empty command", "ms": 0}
        rc, out, err = run_hook(argv, payload, float(h["timeout"]), env)
        return {"script": script, "rc": rc, "out": out, "err": err,
                "ms": int((time.time() - t0) * 1000)}

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(run_one, entries))


def _join_contexts(results: list[dict]) -> str:
    """additionalContext of every hook that exited 0, in settings order."""
    parts = []
    for r in results:
        if r["rc"] != 0:
            if r["rc"] != 2:
                print(f"agy-hook-shim: {r['script']} rc={r['rc']} {r['err'][:200]!r}", file=sys.stderr)
            continue
        ctx = _additional_context(r["out"])
        if ctx:
            parts.append(ctx)
    return "\n\n".join(parts)


def session_start(payload: dict, *, home: str | os.PathLike | None = None,
                  workspace_dir: str | os.PathLike | None = None) -> dict:
    """SessionStart: run the agent's SessionStart hooks once per conversation and inject their context."""
    home_s = str(home) if home else real_home()
    cwd = str(payload.get("cwd") or "")
    conv = str(payload.get("conversationId") or "")
    name, files = settings_for(cwd, home=home_s, workspace_dir=workspace_dir)
    if not name:
        return _skip("SessionStart", payload, "outside agent dir")
    row = _audit_row("SessionStart", agent_for_cwd(cwd), payload)
    try:
        entries = _event_entries(files, "SessionStart", "startup")
        hook_payload = {"session_id": conv, "transcript_path": "", "cwd": cwd,
                        "hook_event_name": "SessionStart", "source": "startup"}
        results = _run_event_hooks(entries, hook_payload, home_s)
        row["hooks"] = [{"script": r["script"], "rc": r["rc"], "ms": r["ms"]} for r in results]
        context = _join_contexts(results)
        row["decision"] = "inject" if context else "none"
        audit(row)
        return _inject(context) if context else {}
    except Exception as e:  # noqa: BLE001 - never block the session start
        row["decision"], row["error"] = "none", f"{type(e).__name__}: {e}"
        audit(row)
        return {}


def _user_prompt(raw) -> str:
    """The user's message from lastUserInput, with the <USER_REQUEST> wrapper cut as split_prompt does."""
    text = raw if isinstance(raw, str) else ""
    if USER_OPEN not in text:
        text = f"{USER_OPEN}{text}\n</USER_REQUEST>"
    return split_prompt(text)


def pre_invocation(payload: dict, *, home: str | os.PathLike | None = None,
                   workspace_dir: str | os.PathLike | None = None) -> dict:
    """PreInvocation: emulate UserPromptSubmit once per user message (every model call re-fires this).

    The prompt hash is saved before the hooks run, so a tool loop never repeats the hook, even when it fails.
    """
    home_s = str(home) if home else real_home()
    cwd = str(payload.get("cwd") or "")
    conv = str(payload.get("conversationId") or "")
    name, files = settings_for(cwd, home=home_s, workspace_dir=workspace_dir)
    if not name:
        return _skip("PreInvocation", payload, "outside agent dir")
    if not conv:
        return _skip("PreInvocation", payload, "no conversationId")
    prompt = _user_prompt(payload.get("lastUserInput"))
    if not prompt:
        return _skip("PreInvocation", payload, "no user message")
    digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()
    state_path = _prompt_state_path(conv)
    if (_load_json(state_path) or {}).get("prompt_hash") == digest:
        return _skip("PreInvocation", payload, "same prompt as the last model call")

    row = _audit_row("PreInvocation", agent_for_cwd(cwd), payload)
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"prompt_hash": digest}), encoding="utf-8")
    except OSError as e:
        # Without the saved hash the next model call would re-run the hooks; skip them instead.
        row["decision"], row["error"] = "none", f"state: {e}"
        audit(row)
        return {}

    try:
        entries = _event_entries(files, "UserPromptSubmit", "")
        hook_payload = {"session_id": conv, "transcript_path": "", "cwd": cwd,
                        "hook_event_name": "UserPromptSubmit", "prompt": prompt}
        results = _run_event_hooks(entries, hook_payload, home_s)
        row["hooks"] = [{"script": r["script"], "rc": r["rc"], "ms": r["ms"]} for r in results]
        for r in results:
            if r["rc"] == 2:
                reason = r["err"].strip() or "blocked by hook (exit 2)"
                row["decision"], row["reason"] = "terminate", reason
                audit(row)
                return {"injectSteps": [{"errorMessage": {"userMessage": reason}}],
                        "terminationBehavior": "terminate"}
        context = _join_contexts(results)
        row["decision"] = "inject" if context else "none"
        audit(row)
        return _inject(context) if context else {}
    except Exception as e:  # noqa: BLE001 - fail open; the hash is already saved
        row["decision"], row["error"] = "none", f"{type(e).__name__}: {e}"
        audit(row)
        return {}


# ---------------------------------------------------------------- entry

def _read_stdin() -> dict:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def main(argv: list[str]) -> int:
    event = argv[0] if argv else ""
    payload: dict = {}
    try:
        payload = _read_stdin()
        if event == "PreToolUse":
            result = pretool(payload)
        elif event == "Stop":
            result = stop(payload)
        elif event == "SessionStart":
            result = session_start(payload)
        elif event == "PreInvocation":
            result = pre_invocation(payload)
        else:
            result = {}
            audit(_audit_row(event, agent_for_cwd(str(payload.get("cwd") or "")), payload, decision="none"))
    except Exception as e:  # noqa: BLE001 - fail open, like Claude's own hook failures
        result = dict(ASK) if event == "PreToolUse" else {}
        try:
            audit(_audit_row(event, agent_for_cwd(str(payload.get("cwd") or "")), payload,
                             decision="ask" if event == "PreToolUse" else "none",
                             error=f"{type(e).__name__}: {e}"))
        except Exception:  # noqa: BLE001
            pass
    print(json.dumps(result))
    return 0
