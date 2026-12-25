"""Model budget preflight: is the budget of a row's model pool spent before its session starts?

The queue checks a model's budget before starting, switches to the other provider
if possible, and otherwise rejects and fails gracefully before calling the
LLM API. The dispatch scripts (invoke-build.sh, invoke-task.sh) call
core/bin/model-budget-check.py, which calls decide() here.

Pools (a model belongs to exactly one):
  gemini      gemini-*                                  agy `Gemini Models` rows (+ `Gemini 4 Argon*` for argon models)
  agy-claude  agy-sonnet, agy-opus                      agy `Claude and GPT models` rows
  claude      haiku, sonnet, opus, fable, claude-*      Claude OAuth usage endpoint (five_hour, seven_day)

A pool with no reading is "unknown" and counts as available: the check fails open, and the runner's
429 fallbacks (desktop-build-runner.sh) stay the net. Nothing here raises to a caller for a probe,
parse, cache or config problem. No lock is ever held: several dispatches read and write the cache at
once, and a lost or torn cache write is only a miss.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent))
import agy_models  # noqa: E402
import paths as _paths  # noqa: E402

CONFIG_FILE = _paths.config_file("model-budget.json")
WEEKLY_USAGE_SCRIPT = Path(os.path.abspath(__file__)).parent.parent / "bin" / "weekly-usage-pct.py"
DEFAULTS = {"enabled": True, "min_remaining_pct": 2.0, "cache_seconds": 120.0}
PROBE_TIMEOUT_S = 25
READINGS_ENV = "MODEL_BUDGET_READINGS_FILE"

POOLS = ("gemini", "agy-claude", "claude")
READING_KEYS = POOLS + ("argon",)

# Models tried after the row's own, in order. Keys are matched by _fallback_key().
_FALLBACKS = {
    "gemini": ("agy-sonnet", "sonnet"),
    "agy-sonnet": ("sonnet",),
    "agy-opus": ("opus",),
    "haiku": ("gemini-4-hydrogen-high", "agy-sonnet"),
    "sonnet": ("agy-sonnet", "gemini-4-hydrogen-high"),
    "opus": ("agy-opus",),
    "other-claude": ("agy-sonnet", "gemini-4-hydrogen-high"),
}


def pool_for(model: Optional[str]) -> str:
    """The pool a model draws on. An unrecognised name is `claude`."""
    m = (model or "").strip().lower()
    if m.startswith("gemini-"):
        return "gemini"
    if m in ("agy-sonnet", "agy-opus"):
        return "agy-claude"
    return "claude"


def _is_agy(model: str) -> bool:
    return pool_for(model) in ("gemini", "agy-claude")


def _fallback_key(model: str) -> str:
    m = (model or "").strip().lower()
    if m.startswith("gemini-"):
        return "gemini"
    return m if m in _FALLBACKS else "other-claude"


def load_config() -> dict:
    """config/model-budget.json over the defaults; a missing or unreadable file is the defaults."""
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        return cfg
    if not isinstance(data, dict):
        return cfg
    if data.get("enabled") is False:
        cfg["enabled"] = False
    for key in ("min_remaining_pct", "cache_seconds"):
        v = data.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            cfg[key] = float(v)
    return cfg


# ---------------------------------------------------------------------------
# Readings
# ---------------------------------------------------------------------------

def _unknown() -> dict:
    return {"remaining": None, "window": None, "reset": None}


def _smallest(rows: list[dict]) -> dict:
    """The window with the smallest remaining over `rows`, as {remaining, window, reset}."""
    rows = [r for r in rows if isinstance(r.get("remaining"), (int, float))]
    if not rows:
        return _unknown()
    r = min(rows, key=lambda x: x["remaining"])
    return {"remaining": float(r["remaining"]), "window": r.get("window"), "reset": r.get("reset")}


def _agy_argv() -> list[str]:
    agy = os.environ.get("AGY_BIN") or str(Path.home() / ".local" / "bin" / "agy")
    if os.access(agy, os.X_OK):
        return [agy, "-p", "/usage"]
    # The Pi has no agy; the desktop's household account does (agent_alias in config/hosts.json).
    import hosts as _hosts
    alias = _hosts.host("desktop").get("agent_alias") or "desktop-wsl"
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", alias,
            ".local/bin/agy", "-p", "/usage"]


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def _agy_readings_from_rows(rows: list[dict]) -> dict:
    gemini = [r for r in rows if _norm(r.get("name")) == "gemini models"]
    argon = [r for r in rows if _norm(r.get("name")).startswith("gemini 4 argon")]
    claude = [r for r in rows if _norm(r.get("name")) == "claude and gpt models"]
    return {"gemini": _smallest(gemini), "argon": _smallest(argon), "agy-claude": _smallest(claude)}


def _probe_agy() -> dict:
    try:
        proc = subprocess.run(_agy_argv(), capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
        return _agy_readings_from_rows(agy_models.parse_usage(proc.stdout))
    except Exception:  # noqa: BLE001 - any probe problem is an unknown reading
        return {"gemini": _unknown(), "argon": _unknown(), "agy-claude": _unknown()}


def _claude_reading_from_json(data: dict) -> dict:
    rows = []
    five = data.get("five_hour")
    if isinstance(five, dict) and isinstance(five.get("utilization"), (int, float)):
        rows.append({"remaining": 100.0 - float(five["utilization"]),
                     "window": "Five Hour Limit Remaining", "reset": five.get("resets_at")})
    seven = data.get("raw", data.get("pct"))
    if isinstance(seven, (int, float)) and not isinstance(seven, bool):
        rows.append({"remaining": 100.0 - float(seven),
                     "window": "Seven Day Limit Remaining", "reset": data.get("resets_at")})
    return _smallest(rows)


def _probe_claude() -> dict:
    try:
        proc = subprocess.run([sys.executable, str(WEEKLY_USAGE_SCRIPT), "--json"],
                              capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
        if proc.returncode != 0:
            return _unknown()
        data = json.loads(proc.stdout)
        return _claude_reading_from_json(data) if isinstance(data, dict) else _unknown()
    except Exception:  # noqa: BLE001
        return _unknown()


def _cache_path() -> Path:
    return _paths.state() / "model-budget-cache.json"


def _normalise(budgets) -> dict:
    out = {}
    src = budgets if isinstance(budgets, dict) else {}
    for key in READING_KEYS:
        v = src.get(key)
        if isinstance(v, dict) and (v.get("remaining") is None
                                    or (isinstance(v.get("remaining"), (int, float))
                                        and not isinstance(v.get("remaining"), bool))):
            out[key] = {"remaining": v.get("remaining"), "window": v.get("window"), "reset": v.get("reset")}
        else:
            out[key] = _unknown()
    return out


def _read_cache(max_age: float) -> Optional[dict]:
    try:
        data = json.loads(_cache_path().read_text())
        ts = float(data["ts"])
        age = time.time() - ts
        if age < 0 or age >= max_age:
            return None
        return _normalise(data["budgets"])
    except Exception:  # noqa: BLE001 - a corrupt or missing cache is a miss
        return None


def _write_cache(budgets: dict) -> None:
    tmp = None
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".model-budget-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(), "budgets": budgets}, fh)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
        tmp = None
    except Exception:  # noqa: BLE001 - never fail on a cache write
        pass
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def read_budgets(*, use_cache: bool = True) -> dict:
    """{"gemini", "agy-claude", "claude", "argon"} -> {remaining, window, reset}; remaining None = unknown."""
    try:
        forced = os.environ.get(READINGS_ENV)
        if forced:
            try:
                return _normalise(json.loads(Path(forced).read_text()))
            except (OSError, ValueError):
                pass  # unreadable hook file: fall through to the normal path
        if use_cache:
            hit = _read_cache(load_config()["cache_seconds"])
            if hit is not None:
                return hit
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f_agy, f_claude = ex.submit(_probe_agy), ex.submit(_probe_claude)
            agy, claude = f_agy.result(), f_claude.result()
        budgets = _normalise({**agy, "claude": claude})
        _write_cache(budgets)
        return budgets
    except Exception:  # noqa: BLE001
        return _normalise({})


# ---------------------------------------------------------------------------
# Decision
# ---------------------------------------------------------------------------

def _reading_for(model: str, budgets: dict) -> dict:
    """The reading that governs `model`: its pool's, and for an argon model the lower of that and argon's."""
    pool = pool_for(model)
    readings = [(budgets.get(pool) or _unknown())]
    if pool == "gemini" and "argon" in model.lower():
        readings.append(budgets.get("argon") or _unknown())
    known = [r for r in readings if isinstance(r.get("remaining"), (int, float))]
    return min(known, key=lambda r: r["remaining"]) if known else _unknown()


def _label(model: str, reading: dict, budgets: dict) -> str:
    """The pool name for a detail line: `gemini (argon)` when the argon limit is the one that governs."""
    pool = pool_for(model)
    if pool == "gemini" and "argon" in model.lower() and reading is budgets.get("argon"):
        return "gemini (argon)"
    return pool


def _spent(reading: dict, min_remaining: float) -> bool:
    rem = reading.get("remaining")
    return isinstance(rem, (int, float)) and rem <= min_remaining


def _pct(v: float) -> str:
    return f"{v:g}%"


def _spent_clause(pool: str, reading: dict) -> str:
    reset = reading.get("reset")
    return f"{pool} spent ({reading.get('window') or 'limit'} {_pct(reading['remaining'])}"\
           + (f", resets {reset})" if reset else ")")


def _reject_clause(pool: str, reading: dict) -> str:
    reset = reading.get("reset")
    return f"{pool} {_pct(reading['remaining'])}" + (f" (resets {reset})" if reset else "")


def decide(model: str, *, agy_ok: bool, budgets: Optional[dict] = None) -> dict:
    """Pick the model to run. Keys: model (None when rejected), requested, switched, rejected, detail."""
    requested = model
    try:
        return _decide(model, agy_ok=agy_ok, budgets=budgets)
    except Exception as e:  # noqa: BLE001 - fail open
        return {"model": requested, "requested": requested, "switched": False, "rejected": False,
                "detail": f"model budget check failed open: {e}"}


def _decide(model: str, *, agy_ok: bool, budgets: Optional[dict]) -> dict:
    cfg = load_config()
    if not cfg["enabled"]:
        return {"model": model, "requested": model, "switched": False, "rejected": False,
                "detail": "model budget check disabled"}
    if budgets is None:
        budgets = read_budgets()
    budgets = _normalise(budgets)
    floor = cfg["min_remaining_pct"]

    candidates = [model] + [c for c in _FALLBACKS[_fallback_key(model)]
                            if (agy_ok or not _is_agy(c)) and c != model]
    spent_pools: list[tuple[str, dict]] = []
    spent_names: set[str] = set()
    for cand in candidates:
        pool = pool_for(cand)
        if pool in spent_names:
            continue
        reading = _reading_for(cand, budgets)
        if _spent(reading, floor):
            spent_names.add(pool)
            spent_pools.append((_label(cand, reading, budgets), reading))
            continue
        if cand == model:
            return {"model": model, "requested": model, "switched": False, "rejected": False,
                    "detail": f"{pool} has budget; running {model}"}
        detail = "; ".join(_spent_clause(p, r) for p, r in spent_pools)
        return {"model": cand, "requested": model, "switched": True, "rejected": False,
                "detail": f"{detail}; switched {model} to {cand}"}
    detail = "no model budget: " + ", ".join(_reject_clause(p, r) for p, r in spent_pools)
    return {"model": None, "requested": model, "switched": False, "rejected": True, "detail": detail}
