"""Static probes: no network, no ssh, no pytest. Each returns a list of Result."""
import glob
import json
import os
import re
import shlex
import shutil
import time

from .context import Result, tail
from .inventory import PSEUDO, deliberately_off, entry_paths, real_paths
from .mcpclient import McpError, McpSession

SCRIPT_EXT = (".py", ".sh", ".js", ".mjs")
HELP_SKIP_NAME = re.compile(r"restart|deploy|install|kill|prune|delete|apply|migrate|push|send|post|notify|upload|poke|"
                            r"buzz|ask|reap|archive|rotate|sync|mirror|cutover|bounce|reload|wake|pause|stop|start|"
                            r"enqueue|dispatch|invoke|hook|watch|heartbeat|cron|backup|rollback|reset|clear", re.I)
SMALL_MCP_SERVERS = {"amos-tools": "mcp/amos-tools-server.py", "self-mod-tools": "mcp/self-mod-tools-server.py",
                     "finance-tools": "mcp/finance-tools-server.py",
                     "home-assistant-tools": "mcp/home-assistant-tools-server.py"}
# Read-only calls only, by tool name. Anything not listed is static-only: SKIP "no read-only probe".
MCP_READ_ALLOWLIST = {"sysmon": {}, "memory": {"action": "status"}, "taskboard": {"action": "list"},
                      "build_queue": {"action": "stats"}}


def _t():
    return time.time()


def _ms(t0):
    return int((_t() - t0) * 1000)


def expand_files(ctx, entry):
    """Concrete files named by the entry (globs expanded, capped; directories not walked)."""
    out = []
    for rel in real_paths(entry):
        if any(c in rel for c in "*?["):
            for base in (ctx.root, ctx.workspace):
                hits = sorted(glob.glob(os.path.join(base, rel)))
                if hits:
                    out.extend(h for h in hits[:50] if os.path.isfile(h))
                    break
            continue
        p = ctx.resolve(rel)
        if p and os.path.isfile(p):
            out.append(p)
    return out


def shebang(path):
    try:
        with open(path, "rb") as fh:
            return fh.readline(200).decode("latin-1")
    except OSError:
        return ""


def script_kind(path):
    if path.endswith(".py"):
        return "py"
    if path.endswith(".sh"):
        return "sh"
    if path.endswith((".js", ".mjs")):
        return "js"
    sb = shebang(path)
    if sb.startswith("#!"):
        if "python" in sb:
            return "py"
        if re.search(r"\b(ba)?sh\b", sb):
            return "sh"
        if "node" in sb:
            return "js"
    return None


# --- path-exists -----------------------------------------------------------

def p_path_exists(ctx, e, token):
    t0 = _t()
    missing, n = [], 0
    for p in entry_paths(e):
        if p.startswith(PSEUDO):
            continue
        n += 1
        if not ctx.chk.path_exists(p, ctx.root, ctx.workspace):
            missing.append(p)
    if missing:
        return [Result(e, "path-exists", "FAIL", "missing: " + ", ".join(missing[:6]), ms=_ms(t0))]
    return [Result(e, "path-exists", "PASS", "%d path(s) exist" % n, ms=_ms(t0))]


# --- syntax ----------------------------------------------------------------

def p_syntax(ctx, e, token):
    t0 = _t()
    bad, checked, notes = [], [], []
    for f in expand_files(ctx, e):
        k = script_kind(f)
        if not k:
            continue
        rel = os.path.relpath(f, ctx.root) if f.startswith(ctx.root) else f
        if k == "py":
            try:
                with open(f, "rb") as fh:
                    compile(fh.read(), f, "exec", dont_inherit=True)
                checked.append(rel)
            except (SyntaxError, ValueError) as ex:
                bad.append("%s: %s" % (rel, ex))
        elif k == "sh":
            rc, out, to = ctx.run(["bash", "-n", f], token, 20)
            (checked if rc == 0 else bad).append(rel if rc == 0 else "%s: %s" % (rel, tail(out, 200)))
        elif k == "js":
            node = shutil.which("node")
            if not node:
                notes.append("node not installed: %s unchecked" % rel)
                continue
            rc, out, to = ctx.run([node, "--check", f], token, 20)
            (checked if rc == 0 else bad).append(rel if rc == 0 else "%s: %s" % (rel, tail(out, 200)))
    if bad:
        return [Result(e, "syntax", "FAIL", "; ".join(bad[:4]), ms=_ms(t0))]
    if not checked:
        return [Result(e, "syntax", "SKIP", "no parseable script in paths" + ("; " + notes[0] if notes else ""), ms=_ms(t0))]
    return [Result(e, "syntax", "WARN" if notes else "PASS",
                   "%d script(s) parse" % len(checked) + ("; " + notes[0] if notes else ""), ms=_ms(t0))]


# --- exec-bit --------------------------------------------------------------

def cron_direct_scripts(ctx):
    """bin/ scripts a crontab line invokes directly (no python3/bash in front)."""
    def build():
        out = set()
        for rel in ctx.chk.CRONTABS:
            p = os.path.join(ctx.root, rel)
            if not os.path.exists(p):
                continue
            for line in open(p, errors="replace"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                body = re.sub(r"^(@\w+|(?:\S+\s+){5})", "", line)
                try:
                    toks = shlex.split(body, comments=False)
                except ValueError:
                    toks = body.split()
                for tok in toks:
                    if re.match(r"^[A-Za-z_]\w*=", tok):
                        continue
                    for k in ctx.chk.cron_line_keys(tok):
                        out.add(k)
                    break
        return out
    return ctx.cached("cron-direct", build)


def p_exec_bit(ctx, e, token):
    t0 = _t()
    direct = cron_direct_scripts(ctx)
    fail, warn, ok = [], [], 0
    for f in expand_files(ctx, e):
        rel = os.path.relpath(f, ctx.root) if f.startswith(ctx.root) else None
        if not rel or not rel.startswith("bin/") or rel.count("/") != 1:
            continue
        if not shebang(f).startswith("#!"):
            continue
        if os.access(f, os.X_OK):
            ok += 1
        elif rel in direct:
            fail.append(rel)
        else:
            warn.append(rel)
    if fail:
        return [Result(e, "exec-bit", "FAIL", "cron invokes directly but not executable: " + ", ".join(fail[:5]), ms=_ms(t0))]
    if warn:
        return [Result(e, "exec-bit", "WARN", "shebang script not executable: " + ", ".join(warn[:5]), ms=_ms(t0))]
    return [Result(e, "exec-bit", "PASS", "%d executable" % ok, ms=_ms(t0))]


# --- help-smoke ------------------------------------------------------------

def help_capable(path):
    """True only when the source shows a side-effect-free --help path."""
    base = os.path.basename(path)
    if HELP_SKIP_NAME.search(base):
        return None
    try:
        src = open(path, errors="replace").read(400000)
    except OSError:
        return None
    k = script_kind(path)
    if k == "py":
        if "ArgumentParser(" in src and "parse_args" in src and re.search(r"if __name__\s*==\s*['\"]__main__['\"]", src):
            return ["--help"]
    elif k == "sh":
        m = re.search(r"^\s*(-h\|--help|--help\|-h|--help|-h)\)", src, re.M)
        if m and re.search(r"[Uu]sage", src):
            return ["--help"]
    return None


def p_help(ctx, e, token):
    t0 = _t()
    ran, bad = [], []
    for f in expand_files(ctx, e)[:3]:
        rel = os.path.relpath(f, ctx.root) if f.startswith(ctx.root) else f
        args = help_capable(f)
        if not args:
            continue
        k = script_kind(f)
        argv = (["python3", f] if k == "py" else ["bash", f]) + args
        rc, out, to = ctx.run(argv, token, 20, cwd=ctx.tmp)
        if to or "Traceback" in out:
            bad.append("%s: %s" % (rel, "timed out" if to else tail(out, 160)))
        else:
            ran.append(rel)
    if bad:
        return [Result(e, "help-smoke", "FAIL", "; ".join(bad[:3]), ms=_ms(t0))]
    if not ran:
        return [Result(e, "help-smoke", "SKIP", "no script with a side-effect-free --help path", ms=_ms(t0))]
    return [Result(e, "help-smoke", "PASS", "--help ran: " + ", ".join(ran), ms=_ms(t0))]


# --- skills and slash commands --------------------------------------------

PATH_MENTION = re.compile(r"(?<![\w/.\-<{$~])((?:bin|lib|mcp|skills|config|docs|projects|scripts|services|\.claude)/"
                          r"[A-Za-z0-9_./\-]+\.(?:py|sh|js|mjs|md|json|yaml|yml|txt|service|timer))\b")


def named_paths_missing(ctx, text, base=None):
    """Paths the text names that exist nowhere: repo root, live workspace, or (for a skill) its own directory."""
    missing = []
    for m in dict.fromkeys(PATH_MENTION.findall(text)):
        if any(c in m for c in "*<>{}") or re.search(r"YYYY|MM-DD", m) or ctx.resolve(m):
            continue
        if base and os.path.exists(os.path.join(base, m)):
            continue
        missing.append(m)
    return missing


def split_frontmatter(text):
    """(frontmatter dict | None | "invalid", body). A strict-YAML failure falls back to line parsing and
    marks the dict with _lenient so the caller can WARN."""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if not m:
        return None, text
    try:
        import yaml
        fm = yaml.safe_load(m.group(1))
    except Exception:
        fm = {k: v.strip() for k, v in re.findall(r"^([A-Za-z_-]+):\s*(.*)$", m.group(1), re.M)}
        fm = dict(fm, _lenient=True) if fm else "invalid"
    return fm, text[m.end():]


def p_skill(ctx, e, token):
    t0 = _t()
    probs, warns, n = [], [], 0
    for rel in real_paths(e):
        if not rel.endswith("SKILL.md"):
            continue
        p = ctx.resolve(rel)
        if not p:
            continue
        n += 1
        text = open(p, errors="replace").read()
        fm, _ = split_frontmatter(text)
        if not isinstance(fm, dict):
            probs.append("%s: no valid frontmatter" % rel)
            continue
        for k in ("name", "description"):
            if not str(fm.get(k) or "").strip():
                probs.append("%s: frontmatter lacks %s" % (rel, k))
        if fm.get("_lenient"):
            warns.append("%s: frontmatter is not strict YAML (unquoted colon in a value) but has name and description" % rel)
        miss = named_paths_missing(ctx, text, os.path.dirname(p))
        if miss:
            probs.append("%s names missing path(s): %s" % (rel, ", ".join(miss[:5])))
    if probs:
        return [Result(e, "skill", "FAIL", "; ".join(probs[:4]), ms=_ms(t0))]
    if warns:
        return [Result(e, "skill", "WARN", "; ".join(warns[:2]), ms=_ms(t0))]
    return [Result(e, "skill", "PASS", "%d SKILL.md parsed, every named path exists" % n, ms=_ms(t0))]


def p_command(ctx, e, token):
    t0 = _t()
    probs, n = [], 0
    for rel in real_paths(e):
        if not (rel.startswith(".claude/commands/") and rel.endswith(".md")):
            continue
        p = ctx.resolve(rel)
        if not p:
            continue
        n += 1
        text = open(p, errors="replace").read()
        if not text.strip():
            probs.append("%s: empty" % rel)
            continue
        fm, _ = split_frontmatter(text)
        if text.startswith("---") and not isinstance(fm, dict):
            probs.append("%s: frontmatter does not parse" % rel)
        miss = named_paths_missing(ctx, text)
        if miss:
            probs.append("%s names missing path(s): %s" % (rel, ", ".join(miss[:5])))
    if probs:
        return [Result(e, "command", "FAIL", "; ".join(probs[:4]), ms=_ms(t0))]
    return [Result(e, "command", "PASS", "%d command file(s) parse, named paths exist" % n, ms=_ms(t0))]


# --- hooks -----------------------------------------------------------------

def hook_wiring(ctx):
    """{normalized script key: [(settings label, event)]} from every settings.json."""
    def build():
        import glob as g
        wiring = {}
        files = sorted(g.glob(os.path.join(ctx.root, "projects/pty-supervisor/agents/*/.claude/settings.json")))
        files.append(ctx.user_settings)
        for f in files:
            try:
                data = json.load(open(f))
            except (OSError, ValueError):
                continue
            label = os.path.relpath(f, ctx.root) if f.startswith(ctx.root) else "~/.claude/settings.json"
            for event, groups in (data.get("hooks") or {}).items():
                for grp in groups or []:
                    for h in grp.get("hooks", []) or []:
                        cmd = h.get("command")
                        if not cmd:
                            continue
                        try:
                            toks = shlex.split(cmd)
                        except ValueError:
                            toks = cmd.split()
                        env = dict(t.split("=", 1) for t in toks if re.match(r"^[A-Za-z_]\w*=", t))
                        keys = {ctx.chk.normalize_cmd_path(t) for t in toks if t.endswith(SCRIPT_EXT)}
                        keys.add(ctx.chk.hook_key(cmd, label, event, grp.get("matcher")))
                        for k in keys:
                            wiring.setdefault(k, []).append((label, event, env))
        return wiring
    return ctx.cached("hook-wiring", build)


def is_hook_entry(e):
    return any(p.startswith("projects/pty-supervisor/hooks/") and p.endswith((".py", ".sh")) for p in real_paths(e)) \
        or str(e.get("area")) == "hooks"


def hook_files(ctx, e):
    out = []
    wiring = hook_wiring(ctx)
    for rel in real_paths(e):
        if rel.endswith((".py", ".sh")) and (rel.startswith("projects/pty-supervisor/hooks/") or rel in wiring):
            out.append(rel)
    return out


def p_hook_wired(ctx, e, token):
    t0 = _t()
    wiring = hook_wiring(ctx)
    files = hook_files(ctx, e)
    if not files:
        return [Result(e, "hook-wired", "SKIP", "entry names no hook script", ms=_ms(t0))]
    off = deliberately_off(e)
    stale = [f for f in files if f in off and f in wiring]
    if stale:
        return [Result(e, "hook-wired", "WARN", "listed as deliberately_off but is wired (stale annotation): " + ", ".join(stale), ms=_ms(t0))]
    unwired = [f for f in files if f not in wiring]
    if unwired and all(f in off for f in unwired):
        return [Result(e, "hook-wired", "SKIP", "deliberately off: " + "; ".join("%s: %s" % (f, off[f]) for f in unwired), ms=_ms(t0))]
    if unwired:
        return [Result(e, "hook-wired", "WARN", "not wired in any settings.json: " + ", ".join(unwired), ms=_ms(t0))]
    where = sorted({"%s:%s" % (w[0], w[1]) for f in files for w in wiring[f]})
    return [Result(e, "hook-wired", "PASS", "wired in %d place(s): %s" % (len(where), "; ".join(where[:3])), ms=_ms(t0))]


RISKY_SRC = re.compile(r"Popen|subprocess|os\.system|urlopen|requests\.|http\.client|socket\.|curl |wget ")


def temp_workspace(ctx, token):
    """A throwaway workspace: code is symlinked from the tree, every directory a hook writes to is empty."""
    ws = os.path.join(ctx.tmp, "ws-%s" % token)
    if not os.path.isdir(ws):
        os.makedirs(ws)
        for d in ("lib", "bin", "config", "projects", "skills", "mcp", "docs", "scripts", ".claude"):
            src = os.path.join(ctx.root, d)
            if d == "config":
                # core/config holds only core defaults; the household overlay is the workspace
                # config/ (HELCARAXE-D2d). Link the overlay when the root has none of its own.
                overlay = os.path.join(ctx.workspace, d)
                if os.path.isdir(overlay) and not os.path.exists(os.path.join(src, "channels.json")):
                    src = overlay
            if os.path.exists(src):
                os.symlink(src, os.path.join(ws, d))
        for d in ("logs", "state", "inbox", "data", "memory", "tasks"):
            os.makedirs(os.path.join(ws, d), exist_ok=True)
    return ws


def p_hook_run(ctx, e, token):
    t0 = _t()
    wiring = hook_wiring(ctx)
    files = hook_files(ctx, e)
    if not files:
        return [Result(e, "hook-run", "SKIP", "entry names no hook script", ms=_ms(t0))]
    notes, bad, ran = [], [], 0
    home = os.path.join(ctx.tmp, "home-%s" % token)
    os.makedirs(home, exist_ok=True)
    for rel in files:
        p = ctx.resolve(rel)
        if not p:
            continue
        events = {w[1] for w in wiring.get(rel, [])} or {"PreToolUse"}
        wenv = (wiring.get(rel) or [(0, 0, {})])[0][2]
        event = "PreToolUse" if "PreToolUse" in events else sorted(events)[0]
        src = open(p, errors="replace").read(400000)
        if event != "PreToolUse" and RISKY_SRC.search(src):
            notes.append("%s: %s hook spawns or reaches out; not run" % (rel, event))
            continue
        payload = {"hook_event_name": event, "session_id": "self-test", "cwd": home, "transcript_path": "",
                   "tool_name": "Bash", "tool_input": {"command": "echo self-test"}, "prompt": "self-test"}
        argv = (["python3", p] if rel.endswith(".py") else ["bash", p])
        ws = temp_workspace(ctx, token)
        rc, out, to = ctx.run(argv, token, 20, cwd=home, stdin=json.dumps(payload),
                              extra_env=dict(wenv, HOME=home, CLAUDE_PROJECT_DIR=home, WORKSPACE=ws,
                                             WORKSPACE_DIR=ws, AMOS_WORKSPACE=ws))
        so = out.strip()
        if to:
            bad.append("%s: timed out" % rel)
        elif rc not in (0, 2):
            bad.append("%s: exit %s %s" % (rel, rc, tail(so, 160)))
        elif "Traceback" in so:
            bad.append("%s: traceback %s" % (rel, tail(so, 160)))
        else:
            ran += 1
            first = so.splitlines()[0] if so else ""
            if first.startswith("{"):
                try:
                    json.loads(so if so.startswith("{") and so.endswith("}") else first)
                except ValueError:
                    pass          # stderr text mixed into the capture; the exit code is the contract
    if bad:
        return [Result(e, "hook-run", "FAIL", "; ".join(bad[:3]), ms=_ms(t0))]
    if not ran:
        return [Result(e, "hook-run", "SKIP", "; ".join(notes) or "not runnable", ms=_ms(t0))]
    return [Result(e, "hook-run", "PASS", "%d hook(s) ran on a canned payload (exit 0/2)" % ran + ("; " + notes[0] if notes else ""), ms=_ms(t0))]


# --- MCP -------------------------------------------------------------------

def p_mcp_tool(ctx, e, token):
    t0 = _t()
    registered = ctx.cached("mcp-registered", lambda: set(ctx.chk.collect_mcp(ctx.root)))
    keys = [p for p in entry_paths(e) if "#" in p and p.split("#", 1)[0].startswith(("mcp/", "lib/"))]
    if not keys:
        return [Result(e, "mcp-tool-registered", "SKIP", "no file#tool path", ms=_ms(t0))]
    missing = [k for k in keys if k not in registered]
    if missing:
        return [Result(e, "mcp-tool-registered", "FAIL", "not registered in the server TOOLS list: " + ", ".join(missing[:5]), ms=_ms(t0))]
    return [Result(e, "mcp-tool-registered", "PASS", "%d tool(s) registered" % len(keys), ms=_ms(t0))]


def mcp_server_names(e):
    return [p.split(":", 1)[1] for p in entry_paths(e) if p.startswith("mcp-server:")]


def p_mcp_server(ctx, e, token):
    t0 = _t()
    names = mcp_server_names(e)
    declared = ctx.cached("mcp-declared", lambda: {k.split(":", 1)[1] for k in ctx.chk.collect_mcp(ctx.root) if k.startswith("mcp-server:")})
    out = []
    for n in names:
        if n not in declared:
            out.append(Result(e, "mcp-server-config", "FAIL", "%s is in no agent .mcp.json" % n, ms=_ms(t0)))
            continue
        out.append(Result(e, "mcp-server-config", "PASS", "%s present in agent .mcp.json files" % n, ms=_ms(t0)))
        script = SMALL_MCP_SERVERS.get(n)
        if not script:
            out.append(Result(e, "mcp-server-start", "SKIP", "%s is not a local python stdio server (remote, npx or http)" % n, ms=_ms(t0)))
            continue
        t1 = _t()
        try:
            sess = McpSession(["python3", os.path.join(ctx.root, script)], ctx.env(token), ctx.root, timeout=40)
            try:
                sess.initialize()
                tools = sess.list_tools()
            finally:
                sess.close()
            out.append(Result(e, "mcp-server-start", "PASS" if tools else "FAIL",
                              "started, tools/list answered %d tool(s)" % len(tools), ms=_ms(t1)))
        except (McpError, OSError) as ex:
            out.append(Result(e, "mcp-server-start", "FAIL", "%s: %s" % (script, ex), ms=_ms(t1)))
    return out


# --- secrets ---------------------------------------------------------------

def p_secret(ctx, e, token):
    t0 = _t()
    bad, n = [], 0
    for p in entry_paths(e):
        if p.startswith("~/.karakos/secrets/"):
            n += 1
            f = os.path.expanduser(p)
            if not os.path.exists(f):
                bad.append("%s missing" % p)
            elif (os.stat(f).st_mode & 0o777) != 0o600:
                bad.append("%s mode %o, want 600" % (p, os.stat(f).st_mode & 0o777))
    if bad:
        return [Result(e, "secret", "FAIL", "; ".join(bad), ms=_ms(t0))]
    return [Result(e, "secret", "PASS", "%d secret file(s) exist, mode 600 (contents never read)" % n, ms=_ms(t0))]


# --- registry --------------------------------------------------------------

def _any_path(e, pred):
    return any(pred(p) for p in real_paths(e))


STATIC = [
    ("path-exists", lambda e: True, p_path_exists),
    ("syntax", lambda e: _any_path(e, lambda p: p.endswith(SCRIPT_EXT) or p.startswith("bin/")), p_syntax),
    ("exec-bit", lambda e: _any_path(e, lambda p: p.startswith("bin/") and p.count("/") == 1), p_exec_bit),
    ("help-smoke", lambda e: _any_path(e, lambda p: p.endswith((".py", ".sh"))), p_help),
    ("skill", lambda e: _any_path(e, lambda p: p.endswith("SKILL.md")), p_skill),
    ("command", lambda e: _any_path(e, lambda p: p.startswith(".claude/commands/")), p_command),
    ("hook-wired", is_hook_entry, p_hook_wired),
    ("hook-run", is_hook_entry, p_hook_run),
    ("mcp-tool-registered", lambda e: any("#" in p and p.split("#", 1)[0].startswith(("mcp/", "lib/")) for p in entry_paths(e)), p_mcp_tool),
    ("mcp-server-config", lambda e: bool(mcp_server_names(e)), p_mcp_server),
    ("secret", lambda e: any(p.startswith("~/.karakos/secrets/") for p in entry_paths(e)), p_secret),
]
