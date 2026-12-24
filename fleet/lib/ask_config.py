"""Install-level settings for asks: ``config/asks.json`` and an optional hooks module.

The install owns ``config/asks.json``; the package ships only ``config/asks.example.json``.
Every key is optional. A missing or unreadable file means the defaults below.

The hooks module (``hooks``: a ``.py`` path under the workspace root) may define any of
the functions named in the install's ask documentation. A missing function means the
package default, so callers use ``hook(name)`` and check for ``None``.

Paths are resolved against the workspace root (``paths.workspace_path()`` unless a
``root`` is passed). Nothing here imports ``bin/ask.py``.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

import paths

DEFAULTS: dict[str, Any] = {
    "state_dir": "data/asks",
    "custom_id_prefix": "kask2",
    "id_hex_len": 10,
    "default_ui": "both",
    "allowed_commands": [],
    "kinds": {},
    "passthrough_keys": [],
    "text_answer_route": None,
    "hooks": None,
}

# Hooks modules keyed by resolved path. A module that failed to load is cached as None,
# so the error is logged once per path, not once per call.
_modules: dict[str, Any] = {}


def _root(root: Optional[os.PathLike | str] = None) -> Path:
    return Path(root) if root is not None else paths.workspace_path()


def _log(root: Path, event: str, **kw: Any) -> None:
    try:
        log = paths.logs() / "ask.jsonl"  # paths seam, not a literal join of the root (R2)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as f:
            f.write(json.dumps({"ts": time.time(), "event": event, **kw}) + "\n")
    except OSError:
        pass


def load(root: Optional[os.PathLike | str] = None) -> dict[str, Any]:
    """The merged settings. A fresh copy each call; unknown keys are ignored."""
    cfg = copy.deepcopy(DEFAULTS)
    try:
        # An explicit root reads that root's config; otherwise the paths seam (overlay, then core default).
        src = paths.config_file("asks.json") if root is None else Path(root) / "config" / "asks.json"  # paths. seam
        raw = json.loads(src.read_text())
    except (OSError, ValueError):
        return cfg
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    return cfg


def _inside(base: Path, rel: str) -> Path:
    """``base / rel``, refusing absolute paths and anything that resolves outside ``base``."""
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
        raise ValueError(f"path must be a relative path under the workspace: {rel!r}")
    target = base / rel
    if not target.resolve().is_relative_to(base.resolve()):
        raise ValueError(f"path escapes the workspace root: {rel!r}")
    return target


def ask_dir(root: Optional[os.PathLike | str] = None) -> Path:
    """Where ask files live: ``state_dir`` under the workspace root (default ``data/asks``)."""
    base = _root(root)
    return _inside(base, load(base)["state_dir"])


ID_HEX_LEN_MIN, ID_HEX_LEN_MAX = 6, 32


def id_hex_len(root: Optional[os.PathLike | str] = None) -> int:
    """Hex digits in a minted ask id: ``id_hex_len`` (6 to 32, default 10).

    A value that is not an int in that range is refused with ValueError, as ``ask_dir`` refuses
    a bad ``state_dir``. A bool is not an int here.
    """
    value = load(root)["id_hex_len"]
    if type(value) is not int or not ID_HEX_LEN_MIN <= value <= ID_HEX_LEN_MAX:
        raise ValueError(f"id_hex_len must be an int from {ID_HEX_LEN_MIN} to {ID_HEX_LEN_MAX}: {value!r}")
    return value


def _hooks_module(root: Optional[os.PathLike | str] = None) -> Any:
    base = _root(root)
    rel = load(base)["hooks"]
    if not rel:
        return None
    try:
        path = _inside(base, rel)
    except ValueError as e:
        _log(base, "hooks-refused", path=rel, error=str(e))
        return None
    key = str(path.resolve())
    if key not in _modules:
        name = "ask_hooks_" + hashlib.sha1(key.encode()).hexdigest()[:12]
        try:
            spec = importlib.util.spec_from_file_location(name, key)
            if spec is None or spec.loader is None:
                raise ImportError("not a Python source file")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _modules[key] = mod
        except Exception as e:  # the hooks file is install code: any failure means no hooks
            _log(base, "hooks-error", path=rel, error=f"{type(e).__name__}: {e}")
            _modules[key] = None
    return _modules[key]


def hook(name: str, root: Optional[os.PathLike | str] = None) -> Optional[Callable[..., Any]]:
    """The hook function ``name`` from the hooks module, or ``None`` when absent."""
    mod = _hooks_module(root)
    fn = getattr(mod, name, None) if mod is not None else None
    return fn if callable(fn) else None


def call(name: str, *args: Any, default: Any = None, root: Optional[os.PathLike | str] = None) -> Any:
    """Call hook ``name`` with ``args``; ``default`` when there is no such hook.

    An exception raised by the hook itself propagates to the caller.
    """
    fn = hook(name, root=root)
    if fn is None:
        return default
    return fn(*args)
