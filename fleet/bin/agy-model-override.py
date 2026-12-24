#!/usr/bin/env python3
"""agy-model-override: read or change an agent's agy (Gemini) fallback model.

Run on the shard's own host by the Discord /model and /effort handlers (lib/herald/discord_adapter.py).

    agy-model-override.py status <agent>
    agy-model-override.py current <agent>
    agy-model-override.py set <agent> <agy-model-id>
    agy-model-override.py effort <agent> <low|medium|high>
    agy-model-override.py switch <agent> <neon|carbon|hydrogen|helium|agy-sonnet|agy-opus>   newest model of that line, same effort, agent answers through agy
    agy-model-override.py unforce <agent>               back to Claude
    agy-model-override.py clear <agent>

<agent> may be a session key `<agent>::<channel id>` (sys_session_scope.override_key): the forced flag and
the agy/effort overrides are then stored under that key only. shards.json is always read under the base agent.

Prints one Discord-ready line. Exit 0 ok, 1 refused.
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib"))
import agy_models  # noqa: E402
import paths as _paths  # noqa: E402

WORKSPACE = pathlib.Path(__file__).resolve().parents[2]
MODEL_MAP = _paths.config_file("agy-model-map.json")
CLAUDE_OVERRIDES = _paths.data() / "agent-model-override.json"
SHARDS = _paths.data() / "shards.json"


def _json(path: pathlib.Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _lookup(data: dict, agent: str):
    """A session key's own entry first, then the base agent's (same order as model_for)."""
    base = agy_models.base_agent(agent)
    return data.get(agent) or (data.get(base) if base != agent else None)


def _label(agent: str) -> str:
    """`**amos**` for the agent, `**amos** session `123`` for a session key."""
    base = agy_models.base_agent(agent)
    if base == agent:
        return f"**{agent}**"
    return f"**{base}** session `{agent.split('::', 1)[1]}`"


def effective(agent: str) -> tuple[str, str]:
    """(agy model id, source) the fallback would use now."""
    ov = agy_models.read_override(agent) or (
        agy_models.read_override(agy_models.base_agent(agent)) if agy_models.base_agent(agent) != agent else None)
    if ov:
        return ov, "override"
    claude = _lookup(_json(CLAUDE_OVERRIDES), agent) or "sonnet"
    mapped = _json(MODEL_MAP).get("map", {}).get(claude)
    return (mapped, f"mapped from `{claude}`") if mapped else (claude, "no map entry")


def status(agent: str) -> str:
    on = (_json(SHARDS).get("shards", {}).get(agy_models.base_agent(agent)) or {}).get("agy_fallback") is True
    model, src = effective(agent)
    lvl = agy_models.effort_of(model)
    return (f"{_label(agent)} agy fallback: {'on' if on else 'off'}; model `{model}` ({src}); "
            f"effort {lvl or 'n/a'}. Allowed: {', '.join(agy_models.AGY_MODEL_IDS)}, `clear`.")


def current(agent: str) -> str:
    on = (_json(SHARDS).get("shards", {}).get(agy_models.base_agent(agent)) or {}).get("agy_fallback") is True
    if not on or not agy_models.is_forced(agent):
        return "claude"
    model, _ = effective(agent)
    lvl = agy_models.effort_of(model)
    if lvl and model.endswith(f"-{lvl}"):
        return f"agy:{model[:-len(lvl) - 1]}:{lvl}"
    return f"agy:{model}:{lvl or 'default'}"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd, agent = argv[1], argv[2]
    arg = argv[3] if len(argv) > 3 else ""
    if cmd == "current":
        print(current(agent))
        return 0
    if cmd == "status":
        print(status(agent))
        return 0
    if cmd == "clear":
        agy_models.write_override(agent, None)
        agy_models.set_forced(agent, False)
    elif cmd == "unforce":
        agy_models.set_forced(agent, False)
        print(f"{_label(agent)} is back on Claude.")
        return 0
    elif cmd == "switch":
        alias = agy_models.parse_family_arg(arg)
        if not alias:
            print(f"Invalid agy line `{arg}`. Allowed: {', '.join(agy_models.FAMILY_ALIASES)}.")
            return 1
        if not (_json(SHARDS).get("shards", {}).get(agy_models.base_agent(agent)) or {}).get("agy_fallback") is True:
            print(f"**{agy_models.base_agent(agent)}** has agy_fallback off in data/shards.json, so it cannot answer through agy.")
            return 1
        # The session's own effort (/effort) wins; a stale agy override's level is only the fallback.
        level = _lookup(_json(_paths.data() / "agent-effort-override.json"), agent)
        if level not in agy_models.AGY_EFFORT_LEVELS:
            level = agy_models.effort_of(effective(agent)[0]) or "medium"
        target = agy_models.switch_target(alias, level)
        if not target:
            print(f"No `{alias}` model in the agy list.")
            return 1
        agy_models.write_override(agent, target)
        agy_models.set_forced(agent, True)
        print(f"{_label(agent)} now answers through agy on `{target}` (effort {level}).")
        return 0
    elif cmd == "set":
        if not agy_models.is_agy_model(arg):
            print(f"Invalid agy model `{arg}`. Allowed: {', '.join(agy_models.AGY_MODEL_IDS)}, `clear`.")
            return 1
        agy_models.write_override(agent, arg)
    elif cmd == "effort":
        if arg not in agy_models.AGY_EFFORT_LEVELS:
            print(f"Invalid agy effort `{arg}`. Allowed: {', '.join(agy_models.AGY_EFFORT_LEVELS)}.")
            return 1
        base, _ = effective(agent)
        target = agy_models.with_effort(base, arg)
        if not target:
            print(f"Cannot set effort on `{base}`: not an agy model id with a level.")
            return 1
        agy_models.write_override(agent, target)
    else:
        print(__doc__)
        return 1
    print(status(agent))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
