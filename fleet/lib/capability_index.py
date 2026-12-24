"""capability_index -- inventory of what the Karakos workspace can do.

Builds data/capabilities.json from the files that already describe the
system (MCP configs and server sources, skills, slash commands, shard
registry, systemd units, bin scripts, the network-devices DB, Home Assistant
states, and the NAMES of secrets and .env keys), and answers keyword lookups
against it.  Karakos review Track B #5.

Hard rule: names only for credentials.  Nothing here reads a secret file's
contents, and the .env parser keeps the part before "=" and throws the rest
away.  .mcp.json "env" blocks contribute key names only.

Entries are flat dicts: {kind, name, description, host, source, ...extras}.
Never injected into any prompt; agents reach it through the amos-tools
`capabilities` tool or `bin/capability-index.py --query`.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
import hosts as _hosts  # noqa: E402

# The household workspace, not core/: collect_config globs config/* under it (HELCARAXE-D2c).
WORKSPACE = _paths.home()
# The live instance, deliberately not this checkout: a worktree falls back to it
# for untracked files (.env, data/network-devices.db). KARAKOS_HOME wins when set.
LIVE_WORKSPACE = Path(os.environ.get("KARAKOS_HOME") or os.path.expanduser("~/.karakos/workspace"))
OUTPUT_REL = "data/capabilities.json"

KINDS = [
    "mcp_server", "mcp_tool", "skill", "command", "host", "leg", "service",
    "config", "script", "device", "ha_entity", "secret", "env_key",
]


def _entry(kind, name, description="", host="", source="", **extra):
    e = {"kind": kind, "name": str(name), "description": " ".join(str(description or "").split())[:400],
         "host": host or "", "source": source or ""}
    e.update(extra)
    return e


def _rel(p, root):
    try:
        return str(Path(p).relative_to(root))
    except ValueError:
        return str(p)


def _canon(p, root):
    """Report a path under the workspace as workspace-relative even when the
    config names it via the live checkout (~/.karakos/workspace/...)."""
    p = Path(p)
    for base in (Path(root), LIVE_WORKSPACE):
        try:
            return Path(root) / p.relative_to(base)
        except ValueError:
            continue
    return p


def _first_existing(*paths):
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    return None


# --------------------------------------------------------------------------
# MCP servers and tools
# --------------------------------------------------------------------------

def _literal(node):
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def parse_server_tools(path):
    """(name, description) pairs for every dict literal in the file that looks
    like an MCP tool definition (has name, description and inputSchema keys)."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        fields = {}
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value in ("name", "description", "inputSchema"):
                fields[k.value] = v
        if set(fields) != {"name", "description", "inputSchema"}:
            continue
        name, desc = _literal(fields["name"]), _literal(fields["description"])
        if not isinstance(name, str) or name in seen:
            continue
        seen.add(name)
        out.append((name, desc if isinstance(desc, str) else ""))
    return out


def collect_mcp(root):
    entries = []
    servers = {}  # name -> {"agents": set, "command": str, "script": str|None, "env_keys": set}
    for mcp_path in sorted(Path(root).glob("projects/pty-supervisor/agents/*/.mcp.json")):
        agent = mcp_path.parent.name
        try:
            cfg = json.loads(mcp_path.read_text())
        except Exception:  # noqa: BLE001
            continue
        for sname, sc in (cfg.get("mcpServers") or {}).items():
            s = servers.setdefault(sname, {"agents": set(), "command": "", "script": None, "env_keys": set()})
            s["agents"].add(agent)
            s["command"] = s["command"] or str(sc.get("command", ""))
            for a in sc.get("args") or []:
                if isinstance(a, str) and a.endswith((".py", ".js")) and not s["script"]:
                    s["script"] = a
            s["env_keys"].update((sc.get("env") or {}).keys())
    for sname, s in sorted(servers.items()):
        agents = sorted(s["agents"])
        entries.append(_entry(
            "mcp_server", sname,
            "MCP server (%s), configured for agents: %s%s" % (
                s["command"] or "?", ", ".join(agents),
                ("; env keys: " + ", ".join(sorted(s["env_keys"]))) if s["env_keys"] else ""),
            source="projects/pty-supervisor/agents/*/.mcp.json", agents=agents))
        script = s["script"]
        if script:
            sp = Path(script)
            if not sp.exists():
                sp = Path(root) / "mcp" / sp.name
            if sp.exists() and sp.suffix == ".py":
                srcs = [sp]
                # amos-tools imports several tool defs from lib/*_mcp.py
                srcs += sorted(Path(root).glob("lib/*_mcp.py")) if sp.name == "amos-tools-server.py" else []
                seen_tools = set()
                for src in srcs:
                    for tname, tdesc in parse_server_tools(src):
                        if (sname, tname) in seen_tools:
                            continue
                        seen_tools.add((sname, tname))
                        entries.append(_entry("mcp_tool", tname, tdesc, source=_rel(_canon(src, root), root),
                                              server=sname, agents=agents))
    return entries


# --------------------------------------------------------------------------
# Skills, commands, scripts
# --------------------------------------------------------------------------

def _frontmatter_description(text):
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if m:
        d = re.search(r"^description:\s*(.+)$", m.group(1), re.M)
        if d:
            return d.group(1).strip().strip("\"'")
    return ""


def _first_prose_line(text):
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith(("#", "---", "```", "<!--")):
            return s
    return ""


def collect_skills(root):
    out = []
    for p in sorted(Path(root).glob("skills/*/SKILL.md")):
        text = p.read_text(encoding="utf-8", errors="replace")
        name_m = re.search(r"^name:\s*(.+)$", text.split("\n---", 1)[0], re.M)
        name = name_m.group(1).strip() if name_m else p.parent.name
        desc = _frontmatter_description(text) or _first_prose_line(text)
        out.append(_entry("skill", name, desc, source=_rel(p, root)))
    return out


def collect_commands(root):
    out = []
    for p in sorted(Path(root).glob(".claude/commands/*.md")):
        text = p.read_text(encoding="utf-8", errors="replace")
        desc = _frontmatter_description(text)
        if not desc:
            lines = [l.strip() for l in text.splitlines() if l.strip()]
            desc = lines[0].lstrip("# ").strip() if lines else ""
        out.append(_entry("command", "/" + p.stem, desc, source=_rel(p, root)))
    return out


def _script_summary(path):
    """First docstring/comment line that describes the script, or ''."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            head = [next(f, "") for _ in range(25)]
    except Exception:  # noqa: BLE001
        return ""
    text = "".join(head)
    if path.suffix == ".py":
        m = re.search(r'(?:^|\n)\s*(?:r)?("""|\'\'\')(.*?)(\1)', text, re.S)
        if m:
            for line in m.group(2).splitlines():
                if line.strip():
                    return line.strip()
        return ""
    for line in head[1:] if head and head[0].startswith("#!") else head:
        s = line.strip()
        if s.startswith("#"):
            s = s.lstrip("#").strip()
            if s and not set(s) <= set("-=_*"):
                return s
        elif s:
            break
    return ""


def collect_scripts(root):
    out = []
    for p in sorted(Path(root).glob("bin/*")):
        if not p.is_file() or p.suffix not in (".py", ".sh", ""):
            continue
        summary = _script_summary(p)
        if summary:
            out.append(_entry("script", p.name, summary, source=_rel(p, root)))
    return out


# --------------------------------------------------------------------------
# Hosts, legs, services, config
# --------------------------------------------------------------------------

def collect_shards(root):
    out, hosts = [], {}
    try:
        shards = json.loads((Path(root) / "data/shards.json").read_text()).get("shards", {})
    except Exception:  # noqa: BLE001
        return out
    for name, sc in sorted(shards.items()):
        host = sc.get("host", "")
        note = (sc.get("note") or "").split(" -- ")[0]
        desc = "agent leg on %s; service %s; hive=%s%s" % (
            host or "?", sc.get("service", "?"), bool(sc.get("hive")), ("; " + note) if note else "")
        out.append(_entry("leg", name, desc, host=host, source="data/shards.json"))
        if host:
            hosts.setdefault(host, []).append(name)
    for host, legs in sorted(hosts.items()):
        out.append(_entry("host", host, "host running legs: " + ", ".join(sorted(legs)),
                          host=host, source="data/shards.json"))
    return out


def collect_services(root):
    out, seen = [], set()
    pats = ["config/*.service", "config/*.timer", "etc/systemd/**/*.service", "etc/systemd/**/*.timer"]
    for pat in pats:
        for p in sorted(Path(root).glob(pat)):
            if p.name in seen:
                continue
            seen.add(p.name)
            desc = ""
            try:
                m = re.search(r"^Description=(.+)$", p.read_text(errors="replace"), re.M)
                desc = m.group(1).strip() if m else ""
            except Exception:  # noqa: BLE001
                pass
            out.append(_entry("service", p.name, desc, source=_rel(p, root)))
    return out


_CRON_HOST_FILES = {
    "config/crontab.known-good": "desktop-wsl",
    "config/crontab.pi.known-good": _hosts.hostname("pi"),
    "config/crontab.pi-lan-jobs.txt": _hosts.hostname("pi"),
}


def collect_config(root):
    out = []
    for rel in sorted(Path(root).glob("config/*")):
        if not rel.is_file() or rel.suffix in (".service", ".timer"):
            continue
        host = _CRON_HOST_FILES.get(str(_rel(rel, root)), "")
        desc = ""
        if rel.suffix in (".txt", ".yaml", ".known-good", ".manifest"):
            desc = _script_summary_text(rel)
        out.append(_entry("config", rel.name, desc, host=host, source=_rel(rel, root)))
    # cron jobs: the trailing "# name" tag on each live crontab line
    for relf, host in _CRON_HOST_FILES.items():
        p = Path(root) / relf
        if not p.exists():
            continue
        for line in p.read_text(errors="replace").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            m = re.search(r"#\s*([a-z0-9][a-z0-9._-]*)\s*$", line)
            if m:
                sched = " ".join(line.split()[:5])
                out.append(_entry("service", "cron:" + m.group(1),
                                  "cron job on %s, schedule '%s'" % (host, sched),
                                  host=host, source=relf))
    return out


def _script_summary_text(p):
    try:
        for line in p.read_text(errors="replace").splitlines()[:10]:
            s = line.strip().lstrip("#").strip()
            if s:
                return s
    except Exception:  # noqa: BLE001
        pass
    return ""


# --------------------------------------------------------------------------
# Devices, Home Assistant
# --------------------------------------------------------------------------

def collect_devices(db_path):
    if not db_path or not Path(db_path).exists():
        return []
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=5)
        rows = con.execute("SELECT ip, hostname, vendor, category, friendly_name FROM devices").fetchall()
        con.close()
    except Exception:  # noqa: BLE001
        return []
    for ip, hostname, vendor, category, friendly in rows:
        name = friendly or hostname or ip or "unknown"
        out.append(_entry("device", name, "LAN device ip=%s vendor=%s category=%s hostname=%s" % (
            ip, vendor, category, hostname), source="data/network-devices.db"))
    return out


def fetch_ha_states(root, timeout=20):
    """Run bin/ha-api.sh states; returns parsed list or None if unreachable."""
    script = _first_existing(Path(root) / "bin/ha-api.sh", LIVE_WORKSPACE / "bin/ha-api.sh")
    if not script:
        return None
    try:
        r = subprocess.run([str(script), "states"], capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        return data if isinstance(data, list) else None
    except Exception:  # noqa: BLE001
        return None


def collect_ha(states):
    out = []
    for s in states or []:
        eid = s.get("entity_id")
        if not eid:
            continue
        friendly = (s.get("attributes") or {}).get("friendly_name", "")
        out.append(_entry("ha_entity", eid, "%s: %s" % (eid.split(".")[0], friendly),
                          source="home-assistant", domain=eid.split(".")[0]))
    return out


# --------------------------------------------------------------------------
# Credential NAMES (never values)
# --------------------------------------------------------------------------

def env_key_names(env_path):
    keys = []
    try:
        for line in Path(env_path).read_text(errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            s = re.sub(r"^export\s+", "", s)
            if "=" in s:
                k = s.split("=", 1)[0].strip()
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                    keys.append(k)
    except Exception:  # noqa: BLE001
        pass
    return sorted(set(keys))


def collect_credentials(secrets_dir, env_path):
    out = []
    if secrets_dir and Path(secrets_dir).is_dir():
        for p in sorted(Path(secrets_dir).iterdir()):
            out.append(_entry("secret", p.name, "credential file name only (value never read)",
                              source="~/.karakos/secrets"))
    if env_path and Path(env_path).exists():
        for k in env_key_names(env_path):
            out.append(_entry("env_key", k, "key in workspace .env (value never read)", source=".env"))
    return out


# --------------------------------------------------------------------------
# Build / load / query
# --------------------------------------------------------------------------

def build_index(root=None, secrets_dir=None, env_path=None, db_path=None, ha_states="auto"):
    root = Path(root or WORKSPACE)
    secrets_dir = secrets_dir if secrets_dir is not None else os.path.expanduser("~/.karakos/secrets")
    env_path = env_path if env_path is not None else _first_existing(
        root / ".env", _paths.home() / ".env", LIVE_WORKSPACE / ".env")
    db_path = db_path if db_path is not None else _first_existing(
        root / "data/network-devices.db", LIVE_WORKSPACE / "data/network-devices.db")
    notes = []
    if ha_states == "auto":
        ha_states = fetch_ha_states(root)
        if ha_states is None:
            notes.append("home assistant unreachable; ha_entity skipped")
    entries = []
    for fn in (collect_mcp, collect_skills, collect_commands, collect_shards, collect_services,
               collect_config, collect_scripts):
        entries.extend(fn(root))
    entries.extend(collect_devices(db_path))
    entries.extend(collect_ha(ha_states))
    entries.extend(collect_credentials(secrets_dir, env_path))
    counts = {}
    for e in entries:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "counts": counts,
            "notes": notes, "entries": entries}


def write_index(index, out_path):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, indent=1, sort_keys=False))
    os.replace(tmp, out_path)


def load_index(path=None):
    p = Path(path) if path else _first_existing(WORKSPACE / OUTPUT_REL, LIVE_WORKSPACE / OUTPUT_REL)
    if not p:
        return None
    try:
        return json.loads(p.read_text())
    except Exception:  # noqa: BLE001
        return None


def query_index(index, query=None, kind=None, limit=25):
    """Every whitespace-separated term in `query` must appear (case-insensitive)
    in name/kind/description/host/source. Name matches rank first."""
    terms = (query or "").lower().split()
    scored = []
    for e in index.get("entries", []):
        if kind and e["kind"] != kind:
            continue
        hay = " ".join([e["name"], e["kind"], e.get("description", ""), e.get("host", ""),
                        e.get("source", "")]).lower()
        if not all(t in hay for t in terms):
            continue
        name = e["name"].lower()
        score = sum(2 if t in name else 0 for t in terms) + (1 if terms and name == terms[0] else 0)
        scored.append((-score, e["kind"], name, e))
    scored.sort(key=lambda x: x[:3])
    return [x[3] for x in scored[: max(1, int(limit))]], len(scored)


def format_results(results, total, index=None):
    if not results:
        return "No capabilities matched."
    lines = []
    for e in results:
        host = (" [%s]" % e["host"]) if e.get("host") else ""
        desc = (" -- " + e["description"][:160]) if e.get("description") else ""
        lines.append("%s: %s%s%s  (%s)" % (e["kind"], e["name"], host, desc, e.get("source", "")))
    if total > len(results):
        lines.append("... %d more; narrow the query or raise limit" % (total - len(results)))
    if index and index.get("generated_at"):
        lines.append("index generated %s" % index["generated_at"])
    return "\n".join(lines)


def tool_capabilities(query=None, kind=None, limit=25):
    """amos-tools entry point."""
    index = load_index()
    if index is None:
        return "Error: no capability index found; run bin/capability-index.py to generate it."
    if kind and kind not in KINDS:
        return "Error: unknown kind '%s'. Kinds: %s" % (kind, ", ".join(KINDS))
    if not query and not kind:
        return "Counts per kind: %s (generated %s). Pass query and/or kind." % (
            json.dumps(index.get("counts", {})), index.get("generated_at"))
    results, total = query_index(index, query, kind, limit or 25)
    return format_results(results, total, index)


CAPABILITIES_TOOL_DEF = {
    "name": "capabilities",
    "description": ("Look up what the Karakos workspace can do: MCP servers and tools, skills, slash commands, "
                    "bin scripts, agent legs and hosts, services and cron jobs, LAN devices, Home Assistant "
                    "entities, and the NAMES (never values) of secrets and .env keys. Nightly-regenerated "
                    "index (data/capabilities.json). `query` terms are all-must-match substrings across name, "
                    "kind, description and host; `kind` filters. Kinds: " + ", ".join(KINDS) + "."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keywords, e.g. 'garage door' or 'home-pi'"},
            "kind": {"type": "string", "enum": KINDS, "description": "Restrict to one kind"},
            "limit": {"type": "integer", "description": "Max results (default 25)"},
        },
    },
}
