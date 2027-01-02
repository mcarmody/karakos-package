"""agy (Gemini) model ids and the per-agent fallback override.

These ids back the Gemini and agy choices in /model, /effort and /usage.
The override file data/agent-agy-model-override.json holds {agent: <agy model id>} and is read by
projects/pty-supervisor/agy_fallback.py when it picks the model for a capped-account turn. It never
touches the Claude session's own model. The Gemini ids come from `agy models`.
`flash` stays an alias so `/model flash` says no such model instead of falling through; `carbon` is the
Gemini 4 line that replaced it in the `/model` choices.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import socket
import sys
import tempfile
from typing import Optional

_LIB_DIR = str(pathlib.Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

AGY_MODEL_IDS = (
    "gemini-4-neon-low",
    "gemini-4-neon-medium",
    "gemini-4-neon-high",
    "gemini-4-neon-xhigh",
    "gemini-4-carbon-low",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-high",
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-xhigh",
    "gemini-helium-low",
    "gemini-helium-medium",
    "gemini-helium-high",
    "gemini-helium-xhigh",
    "claude-opus-5-5-low",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-high",
    "claude-sonnet-5-5-low",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-high",
)
# What `agy models` serves right now (regenerated 2026-12-17, agy 1.6.0: 1.5.21 dropped gemini-3.8-flash-*
# and the argon family, 1.6.0 dropped gemini-pro-orchestrator-argon; 2026-12-21 added the gemini-helium line,
# which is the build queue's default model). build_queue.enqueue() refuses any other
# gemini-* id, so a retired id is an error at add time and not an exit 1 six seconds into a run (ATTERCOP
# issue 2382). Refresh this tuple and AGY_MODEL_IDS above together when `agy models` changes; every gemini id
# in AGY_MODEL_IDS must be served (test_agy_models.py checks it).
AGY_SERVED_GEMINI_IDS = (
    "gemini-4-neon-low",
    "gemini-4-neon-medium",
    "gemini-4-neon-high",
    "gemini-4-neon-xhigh",
    "gemini-4-carbon-low",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-high",
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-xhigh",
    "gemini-helium-low",
    "gemini-helium-medium",
    "gemini-helium-high",
    "gemini-helium-xhigh",
    "gemini-pro-orchestrator-neon",
    "gemini-pro-orchestrator",
)
AGY_EFFORT_LEVELS = ("low", "medium", "high")
OVERRIDE_FILENAME = "agent-agy-model-override.json"
_FAMILY_RE = re.compile(r"^((?:gemini|claude)-[a-z0-9.\-]+)-(low|medium|high|xhigh)$")


def override_path() -> pathlib.Path:
    if os.environ.get("KARAKOS_WORKSPACE"):
        return pathlib.Path(os.environ["KARAKOS_WORKSPACE"]) / "data" / OVERRIDE_FILENAME
    return _paths.data() / OVERRIDE_FILENAME


def is_agy_model(model: str) -> bool:
    return model in AGY_MODEL_IDS


def parse_model_arg(token: str) -> Optional[str]:
    """The agy model id (or "clear") a /model argument names, else None.

    Accepts `agy:<id>`, `agy:clear` and a bare id from AGY_MODEL_IDS. A bare `gemini` is the abc
    proxy pin and is not an agy id, so it returns None.
    """
    t = (token or "").strip().lower()
    if t.startswith("agy:"):
        t = t[4:]
    elif t not in AGY_MODEL_IDS:
        return None
    if t == "clear" or t in AGY_MODEL_IDS:
        return t
    return None


# agy-sonnet / agy-opus are Claude 5.5 models served through agy (billed to the `Claude and GPT models` pool).
FAMILY_ALIASES = ("neon", "carbon", "flash", "hydrogen", "helium", "agy-sonnet", "agy-opus")
_ALIAS_PREFIX = {"agy-sonnet": "claude-sonnet", "agy-opus": "claude-opus"}


def _version_key(model_id: str) -> tuple:
    if model_id.startswith("claude-"):
        return tuple(int(x) for x in re.findall(r"\d+", model_id))
    m = re.match(r"^gemini-(\d+(?:\.\d+)*)-", model_id)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def latest_family(alias: str) -> Optional[str]:
    """The newest family prefix (`gemini-4-neon`, `claude-sonnet-5-5`) for `alias`, from AGY_MODEL_IDS.

    A gemini alias matches a family whose name ends in it; `agy-sonnet` and `agy-opus` match the
    `claude-sonnet` and `claude-opus` families by prefix.
    """
    a = (alias or "").strip().lower()
    if a not in FAMILY_ALIASES:
        return None
    if a in _ALIAS_PREFIX:
        prefix = _ALIAS_PREFIX[a] + "-"
        fams = {m.group(1) for i in AGY_MODEL_IDS if (m := _FAMILY_RE.match(i)) and m.group(1).startswith(prefix)}
    else:
        fams = {m.group(1) for i in AGY_MODEL_IDS if (m := _FAMILY_RE.match(i)) and m.group(1).endswith("-" + a)}
    return max(fams, key=_version_key) if fams else None


def parse_family_arg(token: str) -> Optional[str]:
    """`neon`, `carbon`, `flash`, `hydrogen`, `helium`, `agy-sonnet` or `agy-opus` (optionally `agy:` prefixed) -> the alias; else None."""
    t = (token or "").strip().lower()
    if t.startswith("agy:"):
        t = t[4:]
    return t if t in FAMILY_ALIASES else None


def switch_target(alias: str, level: Optional[str]) -> Optional[str]:
    """The newest `<alias>` model id at `level` (medium when level is unknown)."""
    fam = latest_family(alias)
    if not fam:
        return None
    return with_effort(fam + "-medium", level if level in AGY_EFFORT_LEVELS else "medium")


FORCED_FILENAME = "agy-forced.json"


def forced_path() -> pathlib.Path:
    if os.environ.get("KARAKOS_WORKSPACE"):
        return pathlib.Path(os.environ["KARAKOS_WORKSPACE"]) / "state" / FORCED_FILENAME
    return _paths.state() / FORCED_FILENAME


def base_agent(key: str) -> str:
    """The agent part of a key: `amos::123` -> `amos`, `amos` -> `amos`."""
    return key.split("::", 1)[0]


def is_forced(agent: str, path: Optional[pathlib.Path | str] = None) -> bool:
    """True when `/model neon|carbon|flash|hydrogen|agy-sonnet|agy-opus` switched this agent onto agy by hand (not a Claude cap).

    `agent` may be a composite session key (`amos::123`); it is matched as a literal string.
    """
    target = pathlib.Path(path) if path is not None else forced_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get(agent) is True


def set_forced(agent: str, on: bool, path: Optional[pathlib.Path | str] = None) -> None:
    """Set or clear the forced flag for `agent`, which may be a composite key (`amos::123`), stored literally."""
    target = pathlib.Path(path) if path is not None else forced_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    if on:
        data[agent] = True
    else:
        data.pop(agent, None)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, target)


def parse_effort_arg(token: str) -> Optional[str]:
    """The level a /effort argument `agy:<low|medium|high>` names, else None."""
    t = (token or "").strip().lower()
    if not t.startswith("agy:"):
        return None
    level = t[4:]
    return level if level in AGY_EFFORT_LEVELS or level == "clear" else None


def with_effort(model_id: str, level: str) -> Optional[str]:
    """`model_id` with its trailing level swapped, if the result is a known agy id."""
    m = _FAMILY_RE.match(model_id or "")
    if not m:
        return None
    candidate = f"{m.group(1)}-{level}"
    return candidate if candidate in AGY_MODEL_IDS else None


def effort_of(model_id: str) -> Optional[str]:
    m = _FAMILY_RE.match(model_id or "")
    return m.group(2) if m else None


def read_overrides(path: Optional[pathlib.Path | str] = None) -> dict:
    target = pathlib.Path(path) if path is not None else override_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def read_override(agent: str, path: Optional[pathlib.Path | str] = None) -> Optional[str]:
    val = read_overrides(path).get(agent)
    return val if val in AGY_MODEL_IDS else None


def write_override(agent: str, model_id: Optional[str], path: Optional[pathlib.Path | str] = None) -> None:
    """Set the agent's override, or clear it when `model_id` is None."""
    if model_id is not None and model_id not in AGY_MODEL_IDS:
        raise ValueError(f"not an agy model id: {model_id}")
    target = pathlib.Path(path) if path is not None else override_path()
    data = read_overrides(target)
    if model_id is None:
        data.pop(agent, None)
    else:
        data[agent] = model_id
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".agy-ov-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.chmod(tmp, 0o640)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# `agy -p /usage` rows look like: "Gemini Models<TAB>Weekly Limit Remaining<TAB>100%<TAB>2026-11-14T00:03:06Z"
_USAGE_ROW_RE = re.compile(r"^(?P<name>.+?)\t(?P<window>.+?)\t(?P<pct>\d+(?:\.\d+)?)%\t(?P<reset>\S+)\s*$")


def usage_argv() -> list[str]:
    """argv for `agy -p /usage`. AGY_BIN wins. On the Pi, or where agy is not installed, the
    desktop's agent account runs it: the reading is per subscription, and starting agy on the Pi
    loads six MCP servers from its SD card, which stalls the whole machine (2026-12-29)."""
    import hosts as _hosts
    try:
        on_pi = socket.gethostname() == _hosts.hostname("pi")
    except KeyError:
        on_pi = False
    env_bin = os.environ.get("AGY_BIN")
    agy = env_bin or str(pathlib.Path.home() / ".local" / "bin" / "agy")
    if os.access(agy, os.X_OK) and (env_bin or not on_pi):
        return [agy, "-p", "/usage"]
    desktop = _hosts.host("desktop")
    alias = desktop.get("agent_alias") or desktop.get("ssh_alias") or "desktop"
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", alias,
            ".local/bin/agy", "-p", "/usage"]


def parse_usage(text: str) -> list[dict]:
    """Rows of `agy -p /usage` output as {name, window, remaining, reset}. Unmatched lines are skipped."""
    rows = []
    for line in (text or "").splitlines():
        m = _USAGE_ROW_RE.match(line)
        if m:
            rows.append({"name": m["name"].strip(), "window": m["window"].strip(),
                         "remaining": float(m["pct"]), "reset": m["reset"]})
    return rows
